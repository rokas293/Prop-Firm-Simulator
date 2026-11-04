"""The parity job (docs/experiments/E2_prereg.md section 8): fast simulator vs the real engine with the real legs.

Usage (repo root):
    python -m propbt.research.pass_lab.run_parity --stage signals     # the cache vs the real legs, on its own
    python -m propbt.research.pass_lab.run_parity --stage 1           # 12 cases x 10 starts
    python -m propbt.research.pass_lab.run_parity --stage targeted    # 5-day windows around the rare calendar events
    python -m propbt.research.pass_lab.run_parity --stage 2           # the remaining 40 starts per case
    python -m propbt.research.pass_lab.run_parity --stage mark_clean  # recount all three, then write done.txt
    python -m propbt.research.pass_lab.run_parity --stage stress      # the Amendment 2 cost-stress terms, item 3
Each attempt is appended to reports/E2/parity/<stage>.jsonl as it finishes, so a killed job resumes. The summary
is reports/E2/parity/<stage>.summary.json. Only mark_clean may say the job is clean: see `write_marker`.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
import json
import os
from pathlib import Path
import sys
import time
from typing import Dict, List, Sequence, Tuple
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.research.pass_lab.cache import E2_DIR, load_merged
from propbt.research.pass_lab.fastsim import make_market
from propbt.research.pass_lab.freeze import require_runner_ready
from propbt.research.pass_lab.grid import (
    INSTRUMENTS, PARITY_CASES, ParityCase, parity_stage_1_indices, parity_start_indices,
)
from propbt.research.pass_lab.guard import (
    assert_in_sample, attempt_start_dates, attempt_window_end, in_sample_cut, load_in_sample, trading_days,
)
from propbt.research.pass_lab.parity import Outcome, differences, engine_outcome, event_counts, fast_outcomes
from propbt.research.pass_lab.policy import build_policy
from propbt.research.pass_lab.report_only import STRESS_SLIPPAGE_TICKS, stressed_rules
from propbt.research.pass_lab.signals import record_signals

PARITY_DIR = E2_DIR / "parity"
MARKER_NAME = "done.txt"
CLEAN_STAGES = ("1", "targeted", "2")
TARGETED_HORIZON = 5
SIGNAL_CHECK_DAYS = 2
SIGNAL_CHECK_STRIDE = 5

# Amendment 2 item 3: A and null on each instrument, at sizes that reach the MLL. The first round, then at most 3 growths.
STRESS_CASES = (1, 2, 8, 7)
STRESS_ROUNDS = ((3, 5), (6, 10), (9, 20), (12, 60))     # (starts per case, horizon in trading days)
STRESS_REQUIRED_FILLS = ("n_entries", "n_sl", "n_tp", "n_close", "n_mll")


def targeted_starts(days: List[dt.date], market) -> Dict[str, List[dt.date]]:
    """The trading day before each rare calendar event, found from the timestamps."""
    wall = [d.toordinal() for d in days]
    out: Dict[str, List[dt.date]] = {"phantom": [], "early_close": [], "spring_dst": [], "last_start": []}

    def day_before(event: dt.date) -> dt.date:
        i = int(np.searchsorted(wall, event.toordinal()))
        return days[max(i - 1, 1)]

    phantom_days = np.unique(market.label[market.phantom])
    out["phantom"] = sorted({day_before(dt.date.fromordinal(int(d) + 1)) for d in phantom_days})
    gaps = np.flatnonzero(market.flat_before)
    labels = {dt.date.fromordinal(int(market.label[i])) for i in gaps}
    out["early_close"] = sorted({day_before(d) for d in labels if d in days})
    for year in range(days[0].year, days[-1].year + 1):
        march = [dt.date(year, 3, d) for d in range(8, 15)]
        sunday = next(d for d in march if d.weekday() == 6)
        monday = sunday + dt.timedelta(days=1)
        if days[1] <= monday <= days[-1]:
            out["spring_dst"].append(day_before(monday))
    out["last_start"] = [attempt_start_dates(days)[-1]]
    return out


def jobs_for(stage: str, days: List[dt.date], market) -> List[Tuple[dt.date, int, str]]:
    """(start date, horizon in trading days, why this start) for every attempt of a stage."""
    starts = attempt_start_dates(days)
    if stage == "1":
        return [(starts[i], 60, "stage_1") for i in parity_stage_1_indices(len(starts))]
    if stage == "2":
        done = set(parity_stage_1_indices(len(starts)))
        return [(starts[i], 60, "stage_2") for i in parity_start_indices(len(starts)) if i not in done]
    jobs = []
    for why, dates in targeted_starts(days, market).items():
        jobs += [(d, TARGETED_HORIZON, why) for d in dates]
    return jobs


def _key(case_i: int, start: dt.date, horizon: int, why: str) -> str:
    """`why` is part of it: one targeted start can be the day before two different events."""
    return f"{case_i}|{start.isoformat()}|{horizon}|{why}"


def expected_records(stage: str) -> Counter:
    """Every record a finished stage must hold, worked out from the data and the cases. Nothing the job wrote
    is consulted, so a job that died cannot lower the bar it is measured against."""
    sessions = load_sessions()
    expected: Counter = Counter()
    for symbol in INSTRUMENTS:
        days = trading_days(load_in_sample(symbol), sessions)
        bars, _ = load_merged(symbol)
        jobs = jobs_for(stage, days, make_market(bars))
        for case_i, case in enumerate(PARITY_CASES):
            if case.symbol == symbol:
                expected.update(_key(case_i, start, horizon, why) for start, horizon, why in jobs)
    return expected


def audit_stage(stage: str, expected: Counter, records_path: Path) -> dict:
    """Recount one stage from its records. The summary is not read: it is rewritten after every attempt, so a
    job killed at that moment leaves a summary that looks finished."""
    found: Counter = Counter()
    unreadable = mismatches = 0
    if records_path.exists():
        for line in records_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                key = _key(row["case"], dt.date.fromisoformat(row["start"]), row["horizon"], row["why"])
                has_diffs = bool(row["diffs"])
            except (ValueError, KeyError, TypeError):
                unreadable += 1      # for example the half-written last line of a killed job
                continue
            found[key] += 1
            mismatches += has_diffs
    return {
        "stage": stage, "expected": sum(expected.values()), "records": sum(found.values()),
        "missing": sum((expected - found).values()), "not_expected": sum((found - expected).values()),
        "unreadable": unreadable, "mismatches": mismatches,
    }


def stage_problems(audit: dict) -> List[str]:
    problems = [f"{audit[name]} {name}" for name in ("missing", "not_expected", "unreadable", "mismatches") if audit[name]]
    if audit["expected"] == 0:
        problems.append("nothing was expected, so nothing was checked")
    return [f"stage {audit['stage']}: {audit['records']} records of {audit['expected']} expected, " + ", ".join(problems)] if problems else []


def write_marker(audits: Sequence[dict], marker: Path, stages: Sequence[str] = CLEAN_STAGES) -> List[str]:
    """The one place that may call the parity job clean, and only when every stage's records are exactly what was
    expected. An old marker goes first, so a failure here can never leave a clean one behind."""
    marker.unlink(missing_ok=True)
    problems = [p for audit in audits for p in stage_problems(audit)]
    absent = [s for s in stages if s not in {audit["stage"] for audit in audits}]
    problems += [f"stage {s}: not audited" for s in absent]
    if problems:
        marker.write_text("NOT DONE\n" + "\n".join(problems) + "\n", encoding="utf-8")
    else:
        counts = ", ".join(f"stage {a['stage']} {a['records']} of {a['expected']}" for a in audits)
        marker.write_text(f"all stages clean: {counts}\n", encoding="utf-8")
    return problems


def summary_ok(summary: dict) -> bool:
    return summary["mismatches"] == 0 and summary["done"] == summary["planned"]


def _write_summary(stage: str, path, rows: List[dict], planned: int, t0: float) -> dict:
    outcomes = [Outcome(status=r["fast"]["status"], fail_reason=None, end_ts_ns=None, n_days=0, fills={}, n_rejected=0,
                        balance=0.0, events=r["fast"]["events"]) for r in rows]
    summary = {
        "stage": stage, "planned": planned, "done": len(rows),
        "mismatches": sum(bool(r["diffs"]) for r in rows),
        "not_bit_identical": sum(r["engine"]["balance"] != r["fast"]["balance"] for r in rows),
        "by_status": {s: sum(r["fast"]["status"] == s for r in rows) for s in ("passed", "failed", "incomplete")},
        "fills": {},
        "events": event_counts(outcomes),
        "engine_seconds": round(sum(r["engine_seconds"] for r in rows)),
        "elapsed_seconds_this_run": round(time.time() - t0),
        "mismatch_examples": [r for r in rows if r["diffs"]][:5],
        "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    for r in rows:
        for name, n in r["fast"]["fills"].items():
            summary["fills"][name] = summary["fills"].get(name, 0) + n
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(summary, indent=1), encoding="utf-8")
    tmp.replace(path)
    return summary


def run_stage(stage: str) -> dict:
    contracts, rules, sessions = load_contracts(), load_prop_rules(), load_sessions()
    slippage = load_execution().slippage_ticks
    PARITY_DIR.mkdir(parents=True, exist_ok=True)
    out = PARITY_DIR / f"{stage}.jsonl"
    summary_path = PARITY_DIR / f"{stage}.summary.json"
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    done = {_key(r["case"], dt.date.fromisoformat(r["start"]), r["horizon"], r["why"]) for r in rows}
    t0 = time.time()
    planned = sum(expected_records(stage).values())     # the whole stage from the first summary on, not a running total
    for symbol in INSTRUMENTS:
        df = load_in_sample(symbol)
        days = trading_days(df, sessions)
        bars, signals = load_merged(symbol)
        market = make_market(bars)
        jobs = jobs_for(stage, days, market)
        for case_i, case in enumerate(PARITY_CASES):
            if case.symbol != symbol:
                continue
            ends = [attempt_window_end(days, start, sessions, horizon) for start, horizon, _ in jobs]
            first_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(s, "globex_reopen", sessions).value) for s, _, _ in jobs])
            end_bars = np.array([np.searchsorted(market.ts_ns, e.value) for e in ends])
            fast = fast_outcomes(market, signals, case, first_bars, end_bars, contracts, rules, slippage)
            for (start, horizon, why), end, fast_row in zip(jobs, ends, fast):
                if _key(case_i, start, horizon, why) in done:
                    continue

                def factory():
                    return build_policy(case.config, symbol, case.strategy, contracts, rules, sessions, case.null_seed)

                t1 = time.time()
                engine_row = engine_outcome(df, case, start, end, factory, contracts, rules, sessions, slippage)
                row = {
                    "case": case_i, "config": case.config.id, "symbol": symbol, "strategy": case.strategy,
                    "seed": case.null_seed, "start": start.isoformat(), "horizon": horizon, "why": why,
                    "engine": engine_row.__dict__, "fast": fast_row.__dict__, "diffs": differences(engine_row, fast_row),
                    "engine_seconds": round(time.time() - t1, 2),
                }
                rows.append(row)
                with open(out, "a", encoding="utf-8") as f:
                    f.write(json.dumps(row) + "\n")
                _write_summary(stage, summary_path, rows, planned, t0)
                if row["diffs"]:
                    print(f"MISMATCH {case.config.id} {start}: {row['diffs']}", flush=True)
        del df
    summary = _write_summary(stage, summary_path, rows, planned, t0)
    print(json.dumps({k: summary[k] for k in ("stage", "planned", "done", "mismatches", "not_bit_identical", "by_status", "engine_seconds")}), flush=True)
    return summary


def stress_starts(n_starts: int, count: int) -> List[int]:
    return [round(i * (n_starts - 1) / (count - 1)) for i in range(count)]


def missing_fills(fills: Dict[str, int]) -> List[str]:
    return [name for name in STRESS_REQUIRED_FILLS if not fills.get(name)]


def stress_verdict(summary: dict) -> List[str]:
    problems = [f"{summary['mismatches']} mismatches"] if summary["mismatches"] else []
    return problems + [f"never reached {name}" for name in missing_fills(summary["fills"])]


def run_stress_stage() -> dict:
    """Engine and fast simulator at the stressed terms. It grows only if a required fill type was not reached, stops on
    any mismatch, and prints counts of fills and mismatches, not outcomes."""
    contracts, base_rules, sessions = load_contracts(), load_prop_rules(), load_sessions()
    rules = stressed_rules(base_rules)
    PARITY_DIR.mkdir(parents=True, exist_ok=True)
    out = PARITY_DIR / "stress.jsonl"
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()] if out.exists() else []
    done = {_key(r["case"], dt.date.fromisoformat(r["start"]), r["horizon"], r["why"]) for r in rows}
    t0 = time.time()
    summary: dict = {}
    for round_i, (count, horizon) in enumerate(STRESS_ROUNDS):
        why = f"stress_round_{round_i}"
        for symbol in INSTRUMENTS:
            df = load_in_sample(symbol)
            days = trading_days(df, sessions)
            bars, signals = load_merged(symbol)
            market = make_market(bars)
            starts = attempt_start_dates(days)
            picked = [starts[i] for i in stress_starts(len(starts), count)]
            ends = [attempt_window_end(days, s, sessions, horizon) for s in picked]
            first_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(s, "globex_reopen", sessions).value) for s in picked])
            end_bars = np.array([np.searchsorted(market.ts_ns, e.value) for e in ends])
            for case_i in STRESS_CASES:
                case = PARITY_CASES[case_i]
                if case.symbol != symbol:
                    continue
                fast = fast_outcomes(market, signals, case, first_bars, end_bars, contracts, rules, STRESS_SLIPPAGE_TICKS)
                for start, end, fast_row in zip(picked, ends, fast):
                    if _key(case_i, start, horizon, why) in done:
                        continue

                    def factory():
                        return build_policy(case.config, symbol, case.strategy, contracts, rules, sessions, case.null_seed)

                    t1 = time.time()
                    engine_row = engine_outcome(df, case, start, end, factory, contracts, rules, sessions, STRESS_SLIPPAGE_TICKS)
                    row = {
                        "case": case_i, "config": case.config.id, "symbol": symbol, "strategy": case.strategy,
                        "seed": case.null_seed, "start": start.isoformat(), "horizon": horizon, "why": why,
                        "engine": engine_row.__dict__, "fast": fast_row.__dict__, "diffs": differences(engine_row, fast_row),
                        "engine_seconds": round(time.time() - t1, 2),
                    }
                    rows.append(row)
                    with open(out, "a", encoding="utf-8") as f:
                        f.write(json.dumps(row) + "\n")
                    if row["diffs"]:
                        print(f"MISMATCH {case.config.id} {start}", flush=True)
            del df
        summary = _write_summary("stress", PARITY_DIR / "stress.summary.json", rows, len(rows), t0)
        print(json.dumps({"round": round_i, "attempts": len(rows), "mismatches": summary["mismatches"], "not_bit_identical": summary["not_bit_identical"], "fills": summary["fills"]}), flush=True)
        if summary["mismatches"] or not missing_fills(summary["fills"]):
            break
    return summary


def run_signal_check() -> dict:
    """The cache against the real legs alone: from every 5th start date, and one unchunked two-month run."""
    contracts, rules, sessions = load_contracts(), load_prop_rules(), load_sessions()
    PARITY_DIR.mkdir(parents=True, exist_ok=True)
    report = {"checks": 0, "signals_compared": 0, "mismatches": [], "unchunked": {}}
    for symbol in INSTRUMENTS:
        df = load_in_sample(symbol)
        days = trading_days(df, sessions)
        _, signals = load_merged(symbol)
        cached = list(zip(signals["ts_ns"].tolist(), signals["leg"].tolist(), signals["side"].tolist(), signals["sl_points"].tolist()))
        ts = signals["ts_ns"]

        def from_cache(first: pd.Timestamp, end: pd.Timestamp) -> List[tuple]:
            return cached[int(np.searchsorted(ts, first.value)): int(np.searchsorted(ts, end.value))]

        for start in attempt_start_dates(days)[::SIGNAL_CHECK_STRIDE]:
            end = attempt_window_end(days, start, sessions, SIGNAL_CHECK_DAYS)
            first = session_anchor_utc(start, "globex_reopen", sessions)
            legs = record_signals(df, symbol, start, end, contracts, rules, sessions)
            report["checks"] += 1
            report["signals_compared"] += len(legs)
            if legs != from_cache(first, end):
                report["mismatches"].append({"symbol": symbol, "start": start.isoformat()})
        first_day = next(d for d in days if d >= dt.date(2021, 9, 1))
        end_day = next(d for d in days if d >= dt.date(2021, 11, 1))
        first, end = session_anchor_utc(first_day, "globex_reopen", sessions), session_anchor_utc(end_day, "globex_reopen", sessions)
        whole = record_signals(df, symbol, first_day, end, contracts, rules, sessions)
        report["unchunked"][symbol] = {"signals": len(whole), "equal": whole == from_cache(first, end)}
        del df
    report["updated_utc"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    (PARITY_DIR / "signals.summary.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("checks", "signals_compared", "unchunked")}), "mismatches", len(report["mismatches"]), flush=True)
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", choices=["signals", "1", "targeted", "2", "mark_clean", "stress"], required=True)
    args = parser.parse_args()
    require_runner_ready()
    assert in_sample_cut() == pd.Timestamp("2024-10-13 22:00:00", tz="UTC")
    if args.stage == "signals":
        report = run_signal_check()
        sys.exit(1 if report["mismatches"] or not all(u["equal"] for u in report["unchunked"].values()) else 0)
    if args.stage == "mark_clean":
        audits = [audit_stage(s, expected_records(s), PARITY_DIR / f"{s}.jsonl") for s in CLEAN_STAGES]
        problems = write_marker(audits, PARITY_DIR / MARKER_NAME)
        print(json.dumps({"audits": audits, "problems": problems}), flush=True)
        sys.exit(1 if problems else 0)
    if args.stage == "stress":
        problems = stress_verdict(run_stress_stage())
        if problems:
            print("STRESS PARITY FAILED: " + "; ".join(problems), flush=True)
        sys.exit(1 if problems else 0)
    summary = run_stage(args.stage)
    sys.exit(0 if summary_ok(summary) else 1)


if __name__ == "__main__":
    main()
