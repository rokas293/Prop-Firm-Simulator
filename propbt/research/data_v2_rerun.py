"""A1 and the R2 headline research on data version 1 and 2, side by side, IN-SAMPLE only (#47).

    .venv/Scripts/python.exe -m propbt.research.data_v2_rerun --workers 10
    .venv/Scripts/python.exe -m propbt.research.data_v2_rerun --report-only

One change between the two columns: the bars. Version 1 is re-run here too, through the same code, so the table
compares like with like. Bars come through the in-sample guard, so nothing at or after the cut is loaded.

Re-run (as logged in EXPERIMENT_LOG.md before the first run): A1 (the logged rule and the TradingView-aligned
timing, loss limits off), and for MES/MNQ x strategy.yaml / strategy_session_open.yaml: one backtest under the
Combine rules and one that cannot end, the 90-day Combine attempts, the sampled 365-day MNQ attempts, and the
walk-forward's in-sample grid (its out-of-sample half is not run).

Results are written as they finish to the git-ignored `reports/data_v2_rerun/` (finished jobs are skipped on a
restart); the table goes to `docs/experiments/data_v2_rerun.md`.
"""
from __future__ import annotations

import argparse
import collections
import dataclasses
import datetime as dt
import functools
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import pandas as pd

from propbt.config import (
    PROJECT_ROOT,
    load_contracts,
    load_execution,
    load_prop_rules,
    load_sessions,
)
from propbt.data import quality, versions
from propbt.data.sessions import tag_sessions, trading_day
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType
from propbt.reporting import run_bundle as rb
from propbt.reporting.metrics import pair_trades
from propbt.research.a1 import limits_off, run_a1
from propbt.research.a1_tv_compare import ALIGNED, in_roll_week, profit_factor
from propbt.research.pass_lab.guard import load_in_sample
from propbt.sim.combine import run_combine_attempt
from propbt.sim.config import load_evaluate_config
from propbt.sim.monte_carlo import run_monte_carlo, sample_start_dates
from propbt.sim.walk_forward import apply_overrides, select_most_robust
from propbt.strategy.combined import build_combined_strategy_factory
from propbt.strategy.news_spike import load_news_spike_config
from propbt.strategy.opening_range import load_opening_range_config
from propbt.strategy.session_open import load_session_open_config

ET = "America/New_York"
OUT_DIR = PROJECT_ROOT / "reports" / "data_v2_rerun"
RESULTS = OUT_DIR / "results.json"
REPORT = PROJECT_ROOT / "docs" / "experiments" / "data_v2_rerun.md"
EVALUATE = PROJECT_ROOT / "propbt" / "config" / "evaluate.yaml"
CONFIGS = {"strategy": "strategy.yaml", "session_open": "strategy_session_open.yaml"}
SYMBOLS = ("MNQ", "MES")
VERSIONS = (1, 2)
STRIDE_365 = 6          # R2 ran every 6th start date of the one-year attempts


@functools.cache
def _bars(symbol: str, version: int) -> pd.DataFrame:
    return load_in_sample(symbol, data_version=version)


def _setup(symbol: str, config: str, version: int):
    path = str(PROJECT_ROOT / "propbt" / "config" / CONFIGS[config])
    run_cfg = dataclasses.replace(load_session_open_config(path), symbol=symbol)
    df = _bars(symbol, version).loc[run_cfg.start: run_cfg.end]
    return run_cfg, load_news_spike_config(path), df, load_evaluate_config(str(EVALUATE))


def _factory(run_cfg, news_cfg):
    return build_combined_strategy_factory(
        run_cfg, load_sessions(), news_cfg, news_start=run_cfg.start, news_end=run_cfg.end)


def _unconstrained(prop):
    """The same costs and holding rule, but the Combine can neither end nor lock."""
    return dataclasses.replace(
        prop, profit_target=1e12, mll_initial_offset=1e12, mll_freeze_trigger_balance=None, mll_freeze_floor=None,
        daily_loss_limit=None, consistency_max_pct=None, mll_type="static")


def _trade_rows(trades) -> list[list]:
    """What identifies a trade across the two versions."""
    return [[t.entry_ts.isoformat(), t.side.value, t.entry_price, t.exit_ts.isoformat(), t.exit_price,
             round(t.realized_pnl, 2), t.exit_type.value] for t in trades]


# ---------------------------------------------------------------------------- tasks

def task_a1(timing: str, version: int) -> dict:
    config = load_opening_range_config()
    if timing == "aligned":
        config = dataclasses.replace(config, **ALIGNED)
    bars = _bars(config.symbol, version).loc[config.start: config.end]
    run = run_a1(bars, config, limits_off(load_prop_rules()),
                 roll_schedule=versions.roll_schedule(config.symbol, version))
    return {"timing": timing, "version": version, "trades": _trade_rows(run.trades),
            "r": [t.realized_pnl / t.risk_dollars for t in run.trades]}


def task_single(symbol: str, config: str, version: int) -> dict:
    run_cfg, news_cfg, df, _ = _setup(symbol, config, version)
    contracts, sessions_cfg, execution = load_contracts(), load_sessions(), load_execution()
    prop = load_prop_rules()
    spec = contracts[symbol]
    risk = {}
    legs = [("continuation", run_cfg.continuation), ("mean_reversion", run_cfg.mean_reversion)]
    if news_cfg is not None:
        legs += [("news_continuation", news_cfg.continuation), ("news_mean_reversion", news_cfg.mean_reversion)]
    for name, leg in legs:
        if leg is not None:
            risk[name] = leg.sl_points * spec.point_value * leg.contracts
    session_by_ts = tag_sessions(df, sessions_cfg)["session"]
    out: dict = {"symbol": symbol, "config": config, "version": version, "bars": len(df)}
    for label, rules in (("combine", prop), ("free", _unconstrained(prop))):
        result = run_backtest(
            df, symbol=symbol, strategy=_factory(run_cfg, news_cfg)(), contracts=contracts, prop_rules_config=rules,
            sessions_config=sessions_cfg, slippage_ticks=execution.slippage_ticks,
            roll_schedule=versions.roll_schedule(symbol, version), excluded_days=quality.excluded_days())
        trades = pair_trades(result.fills, session_by_ts, risk)
        stats = rb.compute_run_stats(rb.build_trades_frame(trades, df, symbol, sessions_cfg), result.combine)
        out[label] = {
            "overall": stats["overall"], "status": result.combine.status, "fail_reason": result.combine.fail_reason,
            "days": len(result.combine.day_logs), "balance": result.combine.final_balance,
            "closed_for_roll": sum(f.fill_type is FillType.CLOSED_FOR_ROLL for f in result.fills),
        }
        if label == "free":
            out["trades"] = _trade_rows(trades)
    return out


def start_dates(symbol: str, config: str, version: int) -> list[str]:
    _, _, df, ev = _setup(symbol, config, version)
    mc = ev.monte_carlo
    return [d.isoformat() for d in sample_start_dates(
        df, load_sessions(), 10_000, method=mc.method, stride_days=mc.stride_days, seed=mc.seed,
        warmup_days=mc.warmup_days)]


def task_attempt(symbol: str, config: str, version: int, start: str, horizon: int) -> dict:
    run_cfg, news_cfg, df, ev = _setup(symbol, config, version)
    attempt = run_combine_attempt(
        df, symbol, _factory(run_cfg, news_cfg), load_contracts(), load_prop_rules(), load_sessions(),
        start_date=dt.date.fromisoformat(start), slippage_ticks=load_execution().slippage_ticks,
        warmup_days=ev.monte_carlo.warmup_days, max_calendar_days=horizon,
        roll_schedule=versions.roll_schedule(symbol, version))
    return {"symbol": symbol, "config": config, "version": version, "start": start, "horizon": horizon,
            "status": attempt.combine.status, "fail_reason": attempt.combine.fail_reason,
            "days": attempt.n_trading_days, "balance": attempt.combine.final_balance}


def task_grid(symbol: str, version: int) -> dict:
    """run_walk_forward's in-sample half: the grid, and which point it would select."""
    run_cfg, news_cfg, df, ev = _setup(symbol, "strategy", version)
    sessions_cfg, wf, mc = load_sessions(), ev.walk_forward, ev.monte_carlo
    dates = sample_start_dates(df, sessions_cfg, wf.n_attempts_per_grid_point, method=mc.method,
                               stride_days=mc.stride_days, seed=mc.seed, warmup_days=mc.warmup_days)
    grid = []
    for overrides in wf.param_grid:
        cfg = apply_overrides(run_cfg, overrides)
        grid.append((overrides, run_monte_carlo(
            df, symbol, _factory(cfg, news_cfg), load_contracts(), load_prop_rules(), sessions_cfg, dates,
            slippage_ticks=load_execution().slippage_ticks, warmup_days=mc.warmup_days,
            max_calendar_days=mc.max_calendar_days, roll_schedule=versions.roll_schedule(symbol, version))))
    best = max(select_most_robust(grid), key=lambda g: g.robustness_score)
    m = best.monte_carlo
    return {"symbol": symbol, "version": version, "selected": best.overrides,
            "trades": sum(f.fill_type is FillType.ENTRY for a in m.attempts for f in a.fills),
            "passed": m.n_passed, "failed": m.n_failed, "incomplete": m.n_incomplete}


TASKS = {"a1": task_a1, "single": task_single, "attempt": task_attempt, "grid": task_grid}


def jobs() -> dict[str, tuple[str, tuple]]:
    out: dict[str, tuple[str, tuple]] = {}

    def add(kind: str, *args) -> None:
        out["|".join(map(str, (kind, *args)))] = (kind, args)

    for version in VERSIONS:
        for timing in ("logged", "aligned"):
            add("a1", timing, version)
        for symbol in SYMBOLS:
            add("grid", symbol, version)
            for config in CONFIGS:
                add("single", symbol, config, version)
                dates = start_dates(symbol, config, version)
                horizon = load_evaluate_config(str(EVALUATE)).monte_carlo.max_calendar_days
                for start in dates:
                    add("attempt", symbol, config, version, start, horizon)
                if symbol == "MNQ":
                    for start in dates[::STRIDE_365]:
                        add("attempt", symbol, config, version, start, 365)
    return out


def _save(results: dict) -> None:
    tmp = RESULTS.with_suffix(".tmp")
    tmp.write_text(json.dumps(results), encoding="utf-8")
    os.replace(tmp, RESULTS)


def run(workers: int) -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else {}
    pending = {key: job for key, job in jobs().items() if key not in results}
    print(f"{len(pending)} jobs, {workers} workers", flush=True)
    order = {"grid": 0, "single": 1, "attempt": 2, "a1": 3}
    started, failed = time.time(), 0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(TASKS[kind], *args): key
                   for key, (kind, args) in sorted(pending.items(), key=lambda kv: order[kv[1][0]])}
        for n, future in enumerate(as_completed(futures), start=1):
            key = futures[future]
            try:
                results[key] = future.result()
            except Exception as error:  # noqa: BLE001 - reported, never hidden; the same command retries it
                failed += 1
                print(f"FAILED {key}: {error!r}", flush=True)
                continue
            _save(results)
            if n % 20 == 0 or n == len(futures):
                print(f"{n}/{len(futures)} done, {time.time() - started:.0f}s", flush=True)
    print(f"finished, {failed} failed", flush=True)
    return 1 if failed else 0


# ---------------------------------------------------------------------------- the table

def _table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header),
            *["| " + " | ".join(str(c) for c in row) + " |" for row in rows]]


def _day(iso: str) -> dt.date:
    return pd.Timestamp(iso).tz_convert(ET).date()


def _summary(trades: list[list]) -> list[str]:
    pnl = pd.Series([t[5] for t in trades], dtype=float)
    if not len(pnl):
        return ["0", "-", "-", "-"]
    return [f"{len(pnl)}", f"${pnl.sum():,.0f}", f"{profit_factor(pnl):.3f}", f"{(pnl > 0).mean():.1%}"]


def differing_trades(old: list[list], new: list[list]) -> tuple[int, int, int, int]:
    """Trades present in only one version: (v1 only, v2 only) in expiry weeks, then outside them.

    By the entry's TRADING day: the Sunday evening that opens an expiry week belongs to it."""
    a, b = {tuple(t) for t in old}, {tuple(t) for t in new}
    only = [a - b, b - a]
    sessions = load_sessions()
    inside = [sum(in_roll_week(trading_day(pd.Timestamp(t[0]), sessions)) for t in side) for side in only]
    return inside[0], inside[1], len(only[0]) - inside[0], len(only[1]) - inside[1]


def _flagged(trades: list[list]) -> int:
    degraded = quality.load_data_days().degraded
    return sum(pd.Timestamp(t[0]).date() in degraded for t in trades)


def report(results: dict) -> str:
    missing = [key for key in jobs() if key not in results]
    a1 = {(r["timing"], r["version"]): r for k, r in results.items() if k.startswith("a1|")}
    singles = {(r["symbol"], r["config"], r["version"]): r for k, r in results.items() if k.startswith("single|")}
    attempts = [r for k, r in results.items() if k.startswith("attempt|")]
    grids = {(r["symbol"], r["version"]): r for k, r in results.items() if k.startswith("grid|")}
    horizon = load_evaluate_config(str(EVALUATE)).monte_carlo.max_calendar_days

    lines = [
        "# Data version 2: A1 and R2 re-run, in-sample (#47)", "",
        ("Generated by `python -m propbt.research.data_v2_rerun`. Same code, configs and rules for both columns; only "
        "the bars differ. In-sample only (before trading day 2024-10-14). Logged in `EXPERIMENT_LOG.md` before the "
        "first run: **A1's kill stands, and nothing is tuned from this.**"), "",
        f"Jobs missing: {len(missing)}." + (" The tables below are incomplete." if missing else ""), "",
        "## A1 (MNQ, 2R, loss limits off)", "",
    ]
    rows = []
    for timing in ("logged", "aligned"):
        for v in VERSIONS:
            r = a1[(timing, v)]
            rows.append([timing, f"v{v}", *_summary(r["trades"]), f"{pd.Series(r['r']).mean():+.3f}",
                         _flagged(r["trades"])])
    lines += _table(["timing", "data", "trades", "net", "PF", "win", "mean R", "trades on degraded dates"], rows)
    lines += ["", "By year, the logged rule (the one the kill is judged on):", ""]
    years = sorted({_day(t[0]).year for t in a1[("logged", 1)]["trades"]})
    rows = []
    for year in years:
        row = [year]
        for v in VERSIONS:
            part = [t for t in a1[("logged", v)]["trades"] if _day(t[0]).year == year]
            row.append(" / ".join(_summary(part)[:3]))
        rows.append(row)
    lines += _table(["year", "v1: trades / net / PF", "v2: trades / net / PF"], rows)
    lines += ["", ("Where the two differ (a trade is the same only if entry, exit and result all match; weeks are "
                  "counted by trading day, which starts at 18:00 ET the evening before):"), ""]
    rows = [[timing, *differing_trades(a1[(timing, 1)]["trades"], a1[(timing, 2)]["trades"])]
            for timing in ("logged", "aligned")]
    lines += _table(["timing", "expiry weeks: only v1", "only v2", "other weeks: only v1", "only v2"], rows)

    for label, title in (("free", "## R2: the Combine can neither end nor lock (trade statistics)"),
                         ("combine", "## R2: one backtest under the Combine rules")):
        lines += ["", title, ""]
        rows = []
        for symbol in SYMBOLS:
            for config in CONFIGS:
                for v in VERSIONS:
                    r = singles[(symbol, config, v)][label]
                    o = r["overall"]
                    base = [symbol, config, f"v{v}"]
                    stats = [o["trades"], f"${o['net_pnl_usd']:,.0f}", f"{o['expectancy_r']:+.3f}",
                             f"{o['profit_factor']:.3f}"]
                    if label == "free":
                        rows.append([*base, *stats, f"{o['win_rate']:.1%}", _flagged(singles[(symbol, config, v)]["trades"]),
                                     r["closed_for_roll"]])
                    else:
                        rows.append([*base, r["status"], r["fail_reason"] or "-", r["days"], *stats])
        header = (["instr", "config", "data", "trades", "net", "exp R", "PF", "win", "trades on degraded dates",
                   "closed for roll"] if label == "free"
                  else ["instr", "config", "data", "status", "reason", "days", "trades", "net", "exp R", "PF"])
        lines += _table(header, rows)
    lines += ["", "Where the trade lists of the unending backtests differ:", ""]
    rows = [[s, c, *differing_trades(singles[(s, c, 1)]["trades"], singles[(s, c, 2)]["trades"])]
            for s in SYMBOLS for c in CONFIGS]
    lines += _table(["instr", "config", "expiry weeks: only v1", "only v2", "other weeks: only v1", "only v2"], rows)

    for days, title in ((horizon, f"## R2: Combine attempts, {horizon}-day horizon"),
                        (365, "## R2: MNQ attempts, 365-day horizon (every 6th start date)")):
        lines += ["", title, ""]
        rows = []
        for symbol in SYMBOLS if days == horizon else ("MNQ",):
            for config in CONFIGS:
                by_start: dict[int, dict] = collections.defaultdict(dict)
                for r in attempts:
                    if (r["symbol"], r["config"], r["horizon"]) == (symbol, config, days):
                        by_start[r["version"]][r["start"]] = r
                for v in VERSIONS:
                    count = collections.Counter(r["status"] for r in by_start[v].values())
                    rows.append([symbol, config, f"v{v}", len(by_start[v]), count["passed"], count["failed"],
                                 count["incomplete"]])
                paired = by_start[1].keys() & by_start[2].keys()
                moved = sum(by_start[1][s]["status"] != by_start[2][s]["status"] for s in paired)
                rows.append([symbol, config, "same start, other status", moved, "", "", ""])
        lines += _table(["instr", "config", "data", "attempts", "passed", "failed", "incomplete"], rows)

    lines += ["", "## R2: walk-forward, in-sample grid only (demonstration-scale attempt counts)", ""]
    rows = [[s, f"v{v}", json.dumps(g["selected"]), g["trades"], f"{g['passed']}/{g['failed']}/{g['incomplete']}"]
            for s in SYMBOLS for v in VERSIONS for g in [grids[(s, v)]]]
    lines += _table(["instr", "data", "selected", "trades", "passed/failed/incomplete"], rows)
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args(argv)
    code = 0 if args.report_only else run(args.workers)
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    if code == 0:
        REPORT.write_bytes(report(results).encode("utf-8"))
        print(f"written {REPORT}")
    return code


if __name__ == "__main__":
    sys.exit(main())
