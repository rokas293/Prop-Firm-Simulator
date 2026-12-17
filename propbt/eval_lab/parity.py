"""The parity gate: the real engine against the fast simulator, attempt by attempt, before any result exists.

Sample: E2's shape, 12 (config, seed) cases by 50 evenly spaced starts over the full window, plus short windows
around every calendar event (contract switches, early closes, spring DST, the phantom Sundays), plus one attempt
for every kind of thing the simulator shows happening in these cases that the sample did not reach. A field that
differs anywhere means no certificate, and without one the job runner does not start.

The certificate is keyed by (strategy, params, symbol, data version, rules version, simulator code) and records
the bar file's hash. Records are appended as they finish, so a killed run resumes.

One thing here is not the engine's own: the null of a stop-entry strategy is a coin-flip side entered where the
strategy's stop would fill, and the engine has no order that does that. `NullEntryBroker` supplies that one fill,
in this module only; everything after it (stops, targets, flattening, the prop rules) is the engine's.
"""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import math
import time
from collections import Counter
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from propbt.data import quality, versions
from propbt.data.sessions import session_anchor_utc
from propbt.engine import stepper as stepper_module
from propbt.engine.broker import Broker
from propbt.engine.convention import V3
from propbt.engine.events import Bar, FillType, Order, OrderType, Side
from propbt.engine.restrictions import restrictions_for
from propbt.engine.stepper import REASON_EXCLUDED_DAY
from propbt.eval_lab import cache, store, workers
from propbt.eval_lab.context import load_context
from propbt.eval_lab.grid import Config, GridSpec, configs
from propbt.eval_lab.market import build_market
from propbt.eval_lab.run import (
    engine_credits,
    event_credits,
    prepare,
    resolve,
    rules_for,
    start_arrays,
)
from propbt.eval_lab.sim import (
    EVENT_NAMES,
    FILL_COUNTS,
    STATUS_FAILED,
    STATUS_INCOMPLETE,
    STATUS_PASSED,
    make_terms,
    simulate,
)
from propbt.eval_lab.strategies import NULL_ORDER_REASON, WARMUP_DAYS, get_strategy
from propbt.research.pass_lab.grid import max_micros
from propbt.research.pass_lab.guard import assert_in_sample, attempt_window_end
from propbt.research.pass_lab.parity import Outcome, differences
from propbt.sim.combine import run_combine_attempt

N_CASES = 12
SAMPLE_STARTS = 50
NULL_CASES = {2: 3, 5: 7, 8: 11, 11: 15}      # case index -> seed
CALENDAR_HORIZON = 5
STOP_AFTER_MISMATCHES = 20
BATCH = 5
NO_TRADE_LIMIT = 1_000_000

_STATUS_NAME = {STATUS_PASSED: "passed", STATUS_FAILED: "failed", STATUS_INCOMPLETE: "incomplete"}
_FILL_FIELD = {
    FillType.ENTRY: "n_entries", FillType.STOP_LOSS: "n_sl", FillType.TAKE_PROFIT: "n_tp",
    FillType.DAILY_LOCK_FLATTEN: "n_lock", FillType.MLL_BREACH_FLATTEN: "n_mll",
    FillType.SESSION_CLOSE_FLATTEN: "n_close", FillType.CLOSED_FOR_ROLL: "n_roll",
    FillType.MARKET_CLOSE: "n_exit",
}


# ---- the one engine-side supplement --------------------------------------------------------------------------------

def _trigger(order: Order) -> int | None:
    if not order.reason.startswith(NULL_ORDER_REASON):
        return None
    return int(order.reason.removeprefix(NULL_ORDER_REASON))


class NullEntryBroker(Broker):
    """A coin-flip order of a stop strategy fills when price reaches the level from the STRATEGY's side (at the
    open when gapped through), whichever side the coin gave it."""

    @staticmethod
    def _distance_from_open(bar: Bar, order: Order) -> float:
        trigger = _trigger(order)
        if trigger is None:
            return Broker._distance_from_open(bar, order)
        return max(0.0, trigger * (order.limit_price - bar.open))

    def _try_fill_entry(self, bar: Bar, order: Order):
        trigger = _trigger(order)
        if trigger is None:
            return super()._try_fill_entry(bar, order)
        level = order.limit_price
        if bar.high >= level if trigger == 1 else bar.low <= level:
            base = max(level, bar.open) if trigger == 1 else min(level, bar.open)
            return super()._try_fill_entry(
                dataclasses.replace(bar, open=base), dataclasses.replace(order, order_type=OrderType.MARKET),
            )
        # Not reached: hand the engine an order it cannot fill, so its refusals are counted exactly as usual.
        never = math.inf if order.side is Side.LONG else -math.inf
        return super()._try_fill_entry(
            bar, dataclasses.replace(order, limit_price=never, sl_price=None, tp_price=None),
        )


@contextlib.contextmanager
def engine_broker(null: bool):
    original = stepper_module.Broker
    stepper_module.Broker = NullEntryBroker if null else original
    try:
        yield
    finally:
        stepper_module.Broker = original


# ---- the two sides -------------------------------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Case:
    config: Config
    seed: int | None


def cases(spec: GridSpec) -> list[Case]:
    """Configs spread evenly over the grid; four of the twelve run a random-entry seed."""
    every = configs(spec)
    return [Case(every[round(k * (len(every) - 1) / (N_CASES - 1))], NULL_CASES.get(k)) for k in range(N_CASES)]


@lru_cache(maxsize=1)
def _setup(strategy_id: str, symbol: str, data_version: int):
    ctx = load_context()
    strategy = get_strategy(strategy_id)
    bars, signals = cache.load(strategy, symbol, data_version)
    holding = restrictions_for(strategy.prop_rules(ctx.base_rules)).holding
    market = build_market(bars, holding, strategy.blocks_decisions, versions.roll_schedule(symbol, data_version),
                          quality.excluded_days())
    return ctx, strategy, market, resolve(signals, market, strategy.first_per_bar)


def _days(market) -> list[dt.date]:
    return [dt.date.fromordinal(int(d)) for d in np.unique(market.wall_day)]


def _window(market, days, start: dt.date, horizon: int, sessions) -> tuple[int, int, pd.Timestamp]:
    end_ts = attempt_window_end(days, start, sessions, horizon)
    first = int(np.searchsorted(market.ts_ns, session_anchor_utc(start, "globex_reopen", sessions).value))
    return first, int(np.searchsorted(market.ts_ns, end_ts.value)), end_ts


def fast_outcomes(setup, symbol: str, case: Case, windows: list[tuple[int, int]]) -> list[Outcome]:
    ctx, strategy, market, resolved = setup
    spec = ctx.contracts[symbol]
    rules = rules_for(strategy, case.config, ctx.base_rules)
    config = case.config
    max_trades = NO_TRADE_LIMIT if config.max_trades is None else config.max_trades
    run = prepare(strategy, resolved, market, config, spec, max_micros(rules), case.seed,
                  event_credits(strategy, config, spec, rules, ctx.slippage_ticks, case.seed))
    result = simulate(
        market, run, make_terms(rules, spec, ctx.slippage_ticks, max_trades, config.profit_stop),
        np.array([w[0] for w in windows]), np.array([w[1] for w in windows]),
    )
    out = []
    for a in range(len(windows)):
        status, end_bar = int(result["status"][a]), int(result["end_bar"][a])
        out.append(Outcome(
            status=_STATUS_NAME[status], fail_reason="mll_breach" if status == STATUS_FAILED else None,
            end_ts_ns=None if end_bar < 0 else int(market.ts_ns[end_bar]), n_days=int(result["n_days"][a]),
            fills={name: int(result[name][a]) for name in FILL_COUNTS},
            n_rejected=int(result["n_rejected"][a]), balance=float(result["balance"][a]),
            events=int(result["events"][a]),
        ))
    return out


def engine_outcome(setup, symbol: str, data_version: int, case: Case, start: dt.date, end_ts: pd.Timestamp) -> Outcome:
    ctx, strategy, _, _ = setup
    df = cache.bars_frame(symbol, data_version)
    first = session_anchor_utc(start, "globex_reopen", ctx.sessions) - pd.Timedelta(days=WARMUP_DAYS)
    window = df.iloc[df.index.searchsorted(first): df.index.searchsorted(end_ts)]
    assert_in_sample(window, ctx.sessions)
    rules = rules_for(strategy, case.config, ctx.base_rules)
    credits = engine_credits(event_credits(strategy, case.config, ctx.contracts[symbol], rules, ctx.slippage_ticks,
                                           case.seed))
    with engine_broker(case.seed is not None and strategy.id != "session_open"):
        attempt = run_combine_attempt(
            window, symbol, lambda: strategy.engine_strategy(case.config, symbol, ctx, case.seed), ctx.contracts,
            rules, ctx.sessions, start_date=start,
            slippage_ticks=ctx.slippage_ticks, convention=V3,
            roll_schedule=versions.roll_schedule(symbol, data_version), cash_events=credits,
        )
    combine = attempt.combine
    counts = Counter(f.fill_type for f in attempt.fills)
    end = combine.pass_ts or combine.fail_ts
    fills = {name: 0 for name in FILL_COUNTS}
    fills.update({field: counts.get(kind, 0) for kind, field in _FILL_FIELD.items()})
    return Outcome(
        status=combine.status, fail_reason=combine.fail_reason, end_ts_ns=None if end is None else end.value,
        n_days=len(combine.day_logs), fills=fills,
        n_rejected=sum(r.reason != REASON_EXCLUDED_DAY for r in attempt.rejections),
        balance=float(combine.final_balance),
    )


# ---- the sample ----------------------------------------------------------------------------------------------------

def key(case_i: int, start: dt.date, horizon: int, why: str) -> str:
    return f"{case_i}|{start.isoformat()}|{horizon}|{why}"


def calendar_starts(market, days: list[dt.date], starts: list[dt.date], data_version: int, symbol: str) -> dict:
    """{why: start dates}: the trading day before each calendar event in the data."""
    ordinals = [d.toordinal() for d in days]

    def day_before(ordinal: int) -> dt.date:
        i = int(np.searchsorted(ordinals, ordinal))
        return days[min(max(i - 1, 1), len(days) - CALENDAR_HORIZON)]

    out: dict[str, list[dt.date]] = {}
    out["phantom"] = [day_before(int(d) + 1) for d in np.unique(market.label[market.phantom])]
    out["early_close"] = [day_before(int(d)) for d in np.unique(market.label[np.flatnonzero(market.flat_before)])]
    schedule = versions.roll_schedule(symbol, data_version)
    if schedule is not None:
        first, last = market.ts_ns[0], market.ts_ns[-1]
        inside = [s for s in schedule.switches if first < s.open_at.value < last]
        out["roll_switch"] = [
            day_before(int(market.label[np.searchsorted(market.ts_ns, s.open_at.value)])) for s in inside
        ]
    spring = []
    for year in range(days[0].year, days[-1].year + 1):
        sunday = next(d for d in (dt.date(year, 3, n) for n in range(8, 15)) if d.weekday() == 6)
        if days[1] <= sunday + dt.timedelta(days=1) <= days[-1]:
            spring.append(day_before((sunday + dt.timedelta(days=1)).toordinal()))
    out["spring_dst"] = spring
    out["last_start"] = [starts[-1]]
    return {why: sorted(set(dates)) for why, dates in out.items()}


def _marks(outcome: Outcome) -> set[str]:
    """What happened in one attempt, as names."""
    out = {name for bit, name in EVENT_NAMES.items() if outcome.events & bit}
    out |= {name for name, n in outcome.fills.items() if n}
    out.add(outcome.status)
    if outcome.n_rejected:
        out.add("rejected")
    return out


def plan(setup, spec: GridSpec, sessions) -> tuple[list[tuple], set[str]]:
    """([(case index, start, horizon, why)], the marks the engine-checked attempts must cover)."""
    _, _, market, _ = setup
    days = _days(market)
    horizon = spec.horizon_days
    starts, first_bars, end_bars, _ = start_arrays(market, sessions, horizon)
    spread = (round(i * (len(starts) - 1) / (SAMPLE_STARTS - 1)) for i in range(SAMPLE_STARTS))
    sample = [starts[i] for i in dict.fromkeys(spread)]
    jobs = [(c, start, horizon, "sample") for c in range(N_CASES) for start in sample]
    calendar = calendar_starts(market, days, starts, spec.data_version, spec.symbol)
    for why, dates in calendar.items():
        jobs += [(c, start, CALENDAR_HORIZON, why) for c in range(N_CASES) for start in dates]
    # Everything the simulator shows happening over EVERY start of these cases has to be checked at least once.
    every = [(int(a), int(b)) for a, b in zip(first_bars, end_bars, strict=True)]
    reachable: dict[str, tuple] = {}
    covered: set[str] = set()
    checked = {(c, start, h) for c, start, h, _ in jobs}
    for c, case in enumerate(cases(spec)):
        for start, outcome in zip(starts, fast_outcomes(setup, spec.symbol, case, every), strict=True):
            marks = _marks(outcome)
            for mark in marks:
                reachable.setdefault(mark, (c, start))
            if (c, start, horizon) in checked:
                covered |= marks
    for mark, (c, start) in sorted(reachable.items()):
        if mark not in covered:
            jobs.append((c, start, horizon, f"reach_{mark}"))
    return jobs, set(reachable)


# ---- running it ----------------------------------------------------------------------------------------------------

def directory(strategy, spec: GridSpec, rules_version: int) -> Path:
    name = f"dv{spec.data_version}_{spec.symbol}_rules{rules_version}_{store.sim_hash(strategy)}"
    return store.strategy_dir(strategy) / store.params_hash(strategy) / "parity" / name


def certificate_path(strategy, spec: GridSpec, rules_version: int) -> Path:
    return directory(strategy, spec, rules_version) / "certificate.json"


class NoCertificate(RuntimeError):
    """No current parity certificate: the job runner refuses to start."""


def require_certificate(spec: GridSpec) -> dict:
    strategy = get_strategy(spec.strategy)
    ctx = load_context()
    path = certificate_path(strategy, spec, ctx.base_rules.rules_version)
    if not path.exists():
        raise NoCertificate(f"no parity certificate for this strategy, data version and code: run parity first ({path})")
    certificate = store.read_json(path)
    if certificate.get("clean") is not True:
        raise NoCertificate(f"parity did not pass: {path}")
    if certificate["data_sha256"] != store.data_hash(spec.symbol, spec.data_version):
        raise NoCertificate("the bar file has changed since parity was run")
    return certificate


def run_batch(spec_dict: dict, batch: list[tuple]) -> list[dict]:
    """Engine and simulator on a few attempts. Runs in a worker process."""
    spec = GridSpec.from_dict(spec_dict)
    setup = _setup(spec.strategy, spec.symbol, spec.data_version)
    ctx, _, market, _ = setup
    days = _days(market)
    the_cases = cases(spec)
    rows = []
    for case_i, start_iso, horizon, why in batch:
        case, start = the_cases[case_i], dt.date.fromisoformat(start_iso)
        first, end, end_ts = _window(market, days, start, horizon, ctx.sessions)
        fast = fast_outcomes(setup, spec.symbol, case, [(first, end)])[0]
        t0 = time.time()
        engine = engine_outcome(setup, spec.symbol, spec.data_version, case, start, end_ts)
        rows.append({
            "case": case_i, "config": case.config.id, "seed": case.seed, "start": start_iso, "horizon": horizon,
            "why": why, "engine": engine.__dict__, "fast": fast.__dict__, "diffs": differences(engine, fast),
            "engine_seconds": round(time.time() - t0, 2),
        })
    return rows


def read_records(path: Path) -> dict[str, dict]:
    records = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
                records[key(row["case"], dt.date.fromisoformat(row["start"]), row["horizon"], row["why"])] = row
            except (ValueError, KeyError, TypeError):
                continue          # the half-written last line of a killed run
    return records


def verdict(expected: list[str], records: dict[str, dict], required: set[str]) -> dict:
    """The certificate's numbers, recounted from the records. `clean` only when every expected attempt is there,
    none differs and everything reachable was reached."""
    rows = [records[k] for k in expected if k in records]
    covered: set[str] = set()
    for row in rows:
        covered |= _marks(Outcome(**row["fast"]))
    mismatched = [r for r in rows if r["diffs"]]
    missing = len(expected) - len(rows)
    not_covered = sorted(required - covered)
    counts = {mark: 0 for mark in sorted(required)}
    for row in rows:
        for mark in _marks(Outcome(**row["fast"])) & required:
            counts[mark] += 1
    return {
        "expected": len(expected), "records": len(rows), "missing": missing, "mismatches": len(mismatched),
        "not_bit_identical": sum(r["engine"]["balance"] != r["fast"]["balance"] for r in rows),
        "not_covered": not_covered, "attempts_showing": counts,
        "engine_seconds": round(sum(r["engine_seconds"] for r in rows)),
        "mismatch_examples": mismatched[:5],
        "clean": bool(expected) and not missing and not mismatched and not not_covered,
    }


def run(
    spec: GridSpec, log: Callable[[str], None] = print, should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[int, int], None] = lambda done, total: None, limit: int | None = None,
) -> dict:
    """Check this spec's strategy, symbol and data version; write the certificate."""
    strategy = get_strategy(spec.strategy)
    ctx = load_context()
    workers.run_tasks(cache.record_month, cache.missing_months(strategy, spec.symbol, spec.data_version),
                      should_stop=should_stop, log=log, limit=limit)
    cache.merge(strategy, spec.symbol, spec.data_version)
    setup = _setup(spec.strategy, spec.symbol, spec.data_version)
    jobs, required = plan(setup, spec, ctx.sessions)
    out = directory(strategy, spec, ctx.base_rules.rules_version)
    out.mkdir(parents=True, exist_ok=True)
    (out / "certificate.json").unlink(missing_ok=True)
    records_path = out / "records.jsonl"
    records = read_records(records_path)
    expected = [key(*job) for job in jobs]
    todo = [(c, start.isoformat(), h, why) for c, start, h, why in jobs if key(c, start, h, why) not in records]
    log(f"parity: {len(jobs)} attempts, {len(todo)} to run")
    batches = [(spec.to_dict(), todo[i: i + BATCH]) for i in range(0, len(todo), BATCH)]
    mismatches = [sum(bool(r["diffs"]) for r in records.values())]
    done = [len(jobs) - len(todo)]

    def on_done(_args, rows):
        with open(records_path, "a", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")
                if row["diffs"]:
                    mismatches[0] += 1
                    log(f"MISMATCH {row['config']} seed {row['seed']} {row['start']}: {row['diffs']}")
        done[0] += len(rows)
        on_progress(done[0], len(jobs))

    def stop():
        return should_stop() or mismatches[0] >= STOP_AFTER_MISMATCHES

    try:
        workers.run_tasks(run_batch, batches, on_done=on_done, should_stop=stop, log=log, limit=limit)
    except workers.Stopped:
        if should_stop():
            raise
    result = verdict(expected, read_records(records_path), required)
    result.update(
        strategy=spec.strategy, params=strategy.params(), params_hash=store.params_hash(strategy),
        symbol=spec.symbol, data_version=spec.data_version, rules_version=ctx.base_rules.rules_version,
        sim_hash=store.sim_hash(strategy), data_sha256=store.data_hash(spec.symbol, spec.data_version),
        cases=[{"config": c.config.id, "seed": c.seed} for c in cases(spec)],
        created_utc=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
    )
    store.write_json(out / "certificate.json", result)
    log(json.dumps({k: result[k] for k in ("clean", "expected", "records", "mismatches", "not_bit_identical",
                                            "not_covered", "engine_seconds")}))
    return result
