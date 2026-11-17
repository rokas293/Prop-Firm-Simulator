"""The fast simulator against the real engine (broker, portfolio, tracker, stepper, PassLabPolicy). Inputs are
synthetic so that rare events are forced. Signals are scripted here to keep it quick; the job in
run_parity.py repeats this with the real legs on the real data."""
from __future__ import annotations

from collections import Counter
import datetime as dt
import json
from typing import Dict, List

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.engine.events import Order, OrderType, Side
from propbt.engine.restrictions import restrictions_for
from propbt.research.pass_lab import fastsim
from propbt.research.pass_lab.cache import load_merged, merged_path
from propbt.research.pass_lab.fastsim import make_market, null_sides
from propbt.research.pass_lab.grid import PARITY_CASES, PassLabConfig, ParityCase, max_micros, rules_for
from propbt.research.pass_lab.guard import (
    HORIZON_TRADING_DAYS, attempt_start_dates, attempt_window_end, load_in_sample, trading_days,
)
from propbt.research.pass_lab.parity import differences, engine_outcome, event_counts, fast_outcomes
from propbt.research.pass_lab.policy import PassLabPolicy, build_policy, null_side
from propbt.research.pass_lab.run_parity import _key, audit_stage, expected_records, summary_ok, write_marker
from propbt.research.pass_lab.signals import bar_chunk, merge_chunks
from propbt.sim.combine import run_combine_attempt
from tests.conftest import make_ohlcv

RULES = load_prop_rules()
SESSIONS = load_sessions()
CONTRACTS = load_contracts()
HOLDING = restrictions_for(RULES).holding


class Scripted:
    def __init__(self, rows: Dict[int, List[tuple]], symbol: str):
        self.rows, self.symbol = rows, symbol

    def on_bar(self, state):
        return [
            Order(ts=state.bar.ts, symbol=self.symbol, side=Side.LONG if side > 0 else Side.SHORT,
                  order_type=OrderType.MARKET, contracts=1, sl_points=sl, tp_points=sl * 1.5,
                  reason="continuation:x" if leg == 0 else "mean_reversion:x")
            for leg, side, sl in self.rows.get(state.bar.ts.value, [])
        ]


def build_rows(df: pd.DataFrame, seed: int) -> Dict[int, List[tuple]]:
    """Signals on about 2% of bars, some with both legs on one bar."""
    rng = np.random.default_rng(seed)
    rows: Dict[int, List[tuple]] = {}
    for ts in df.index[rng.random(len(df)) < 0.02]:
        side = int(rng.choice([-1, 1]))
        rows[ts.value] = [(0, side, 10.0)]
        if rng.random() < 0.2:
            rows[ts.value].append((1, -side, 8.0))
    return rows


def cached(df: pd.DataFrame, first_day: dt.date, rows: Dict[int, List[tuple]]):
    start = session_anchor_utc(first_day, "globex_reopen", SESSIONS)
    chunk = bar_chunk(df, start, df.index[-1] + pd.Timedelta(minutes=1), SESSIONS)
    flat = [(t, *row) for t in sorted(rows) if t >= start.value for row in rows[t]]
    chunk.update(
        sig_ts_ns=np.array([r[0] for r in flat], dtype=np.int64), sig_leg=np.array([r[1] for r in flat], dtype=np.int8),
        sig_side=np.array([r[2] for r in flat], dtype=np.int8), sig_sl=np.array([r[3] for r in flat], dtype=np.float64),
    )
    bars, signals = merge_chunks([chunk], RULES)
    return make_market(bars), signals


def compare(df, rows, market, signals, case: ParityCase, starts: List[dt.date]):
    """Run each start through both; return the fast outcomes and every difference."""
    first_bars, end_bars, engine = [], [], []
    end_ts = df.index[-1] + pd.Timedelta(minutes=1)
    spec = CONTRACTS[case.symbol]
    rules = rules_for(case.config, RULES)

    def factory():
        return PassLabPolicy(Scripted(rows, case.symbol), case.config, spec.point_value, max_micros(rules), HOLDING,
                             null_seed=case.null_seed)

    for start in starts:
        anchor = session_anchor_utc(start, "globex_reopen", SESSIONS)
        first_bars.append(int(np.searchsorted(market.ts_ns, anchor.value)))
        end_bars.append(int(np.searchsorted(market.ts_ns, end_ts.value)))
        engine.append(engine_outcome(df, case, start, end_ts, factory, CONTRACTS, RULES, SESSIONS, 1))
    fast = fast_outcomes(market, signals, case, np.array(first_bars), np.array(end_bars), CONTRACTS, RULES, 1)
    diffs = [(start, d) for start, e, f in zip(starts, engine, fast) for d in differences(e, f)]
    return fast, diffs


def walk(start: str, days: int, seed: int, scale: float, price: float = 15000.0, keep=None) -> pd.DataFrame:
    idx = pd.date_range(start, periods=days * 1440, freq="1min", tz="UTC")
    ny = idx.tz_convert("America/New_York")
    closed = (ny.hour == 17) | (ny.dayofweek == 5) | ((ny.dayofweek == 6) & (ny.hour < 18)) | ((ny.dayofweek == 4) & (ny.hour >= 17))
    idx = idx[~closed]
    if keep is not None:
        idx = idx[keep(idx)]
    rng = np.random.default_rng(seed)
    n = len(idx)
    regime = np.where((np.arange(n) // 240) % 4 == 0, 3.0, 1.0) * scale
    closes = price + np.round(np.cumsum(rng.normal(0, regime)) * 4) / 4
    opens = np.concatenate(([closes[0]], closes[:-1]))
    wick = np.round(rng.exponential(regime) * 4) / 4
    return make_ohlcv(idx, opens, np.maximum(opens, closes) + wick, np.minimum(opens, closes) - wick, closes, [10] * n)


def early_close_keep(day: str):
    """Bars stop at 13:15 ET on `day`, as on a CME early close."""
    def keep(idx):
        ny = idx.tz_convert("America/New_York")
        wall = ny.tz_localize(None)
        return ~((wall >= pd.Timestamp(f"{day} 13:15")) & (wall < pd.Timestamp(f"{day} 18:00")))
    return keep


CONFIGS = [
    PassLabConfig(1000, 1.0, 2, None, True, 0.55, "first_signal"),
    PassLabConfig(1500, 3.0, 2, 1500.0, False, 0.50, "first_signal"),
    PassLabConfig(250, 3.0, 2, None, True, 0.55, "first_signal"),
    PassLabConfig(750, 1.5, 1, None, False, 0.55, "ny_only"),
    PassLabConfig(1500, 1.0, 2, 1500.0, True, 0.50, "ny_only"),
    PassLabConfig(500, 2.0, 2, None, False, 0.50, "first_signal"),
]


@pytest.mark.parametrize("symbol", ["MNQ", "MES"])
@pytest.mark.parametrize("seed", [1, 2])
def test_fast_simulator_matches_the_engine_on_noisy_markets(symbol, seed):
    # 2023-10-30 to 2023-11-23: spans the fall-back Sunday, with a 13:15 ET close on 2023-11-15
    df = walk("2023-10-30 00:00:00", 24, seed, scale=1.2 if symbol == "MNQ" else 0.5,
              price=15000.0 if symbol == "MNQ" else 4300.0, keep=early_close_keep("2023-11-15"))
    rows = build_rows(df, seed)
    market, signals = cached(df, dt.date(2023, 10, 31), rows)
    starts = [dt.date(2023, 10, 31), dt.date(2023, 11, 3), dt.date(2023, 11, 14)]
    for i, config in enumerate(CONFIGS):
        case = ParityCase(symbol, "B" if i % 3 == 2 else "A", 5 if i % 3 == 2 else None, config)
        _, diffs = compare(df, rows, market, signals, case, starts)
        assert diffs == [], f"{config.id}: {diffs[:3]}"


def test_the_synthetic_markets_reach_every_required_event():
    """Coverage for what the parity report must count: every event fires somewhere in these markets."""
    seen: Dict[str, int] = {}
    for symbol, seed, scale, price in (("MNQ", 1, 1.2, 15000.0), ("MES", 3, 0.5, 4300.0), ("MNQ", 7, 3.0, 15000.0)):
        df = walk("2023-10-30 00:00:00", 24, seed, scale=scale, price=price, keep=early_close_keep("2023-11-15"))
        rows = build_rows(df, seed)
        market, signals = cached(df, dt.date(2023, 10, 31), rows)
        starts = [dt.date(2023, 10, 31), dt.date(2023, 11, 3), dt.date(2023, 11, 14)]
        for config in CONFIGS:
            fast, diffs = compare(df, rows, market, signals, ParityCase(symbol, "A", None, config), starts)
            assert diffs == []
            for name, n in event_counts(fast).items():
                seen[name] = seen.get(name, 0) + n
    # Reached deterministically by the scripted scenarios below instead:
    scripted_only = {"gap_day_flatten", "stale_eod_balance", "target_hit_then_later_consistency_pass", "phantom_night_trade"}
    assert {k for k, v in seen.items() if v == 0} <= scripted_only, seen


# ---- scripted scenarios: one event each, on exact prices ----------------------------------------------------

def flat_market(start_et: str, end_et: str, price: float = 15000.0, skip=None) -> pd.DataFrame:
    idx = pd.date_range(pd.Timestamp(start_et, tz="America/New_York"), pd.Timestamp(end_et, tz="America/New_York"), freq="1min").tz_convert("UTC")
    ny = idx.tz_convert("America/New_York")
    closed = (ny.hour == 17) | (ny.dayofweek == 5) | ((ny.dayofweek == 6) & (ny.hour < 18)) | ((ny.dayofweek == 4) & (ny.hour >= 17))
    idx = idx[~closed]
    if skip is not None:
        idx = idx[skip(idx)]
    n = len(idx)
    return make_ohlcv(idx, [price] * n, [price + 0.25] * n, [price - 0.25] * n, [price] * n, [10] * n)


def _set(df: pd.DataFrame, at_et: str, **values) -> None:
    ts = pd.Timestamp(at_et, tz="America/New_York").tz_convert("UTC")
    for column, value in values.items():
        df.loc[ts, column] = value


def _rows_at(*times_et_sides) -> Dict[int, List[tuple]]:
    return {pd.Timestamp(t, tz="America/New_York").tz_convert("UTC").value: [(0, side, 10.0)] for t, side in times_et_sides}


def test_known_issue_gap_day_flatten_lands_on_the_next_day_in_both():
    """E2_prereg section 10, issue 1, shown on the real engine: the close falls in a gap, the flatten is booked on
    the first bar after it, and the tracker closes the old day WITHOUT it."""
    day = "2023-11-15"
    df = flat_market("2023-11-14 18:00", "2023-11-16 12:00", skip=early_close_keep(day))
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, f"{day} 13:14", close=14995.0, low=14995.0, open=15000.0)       # the last bar before the gap; stop not hit
    rows = _rows_at((f"{day} 09:00", 1))
    config = PassLabConfig(500, 3.0, 2, None, False, 0.55, "first_signal")
    case = ParityCase("MNQ", "A", None, config)

    def factory():
        return PassLabPolicy(Scripted(rows, "MNQ"), config, 2.0, 50, HOLDING)

    rules = rules_for(config, RULES)
    attempt = run_combine_attempt(df, "MNQ", factory, CONTRACTS, rules, SESSIONS, start_date=dt.date(2023, 11, 15), warmup_days=0)
    flatten = [f for f in attempt.fills if f.fill_type.value == "session_close_flatten"]
    assert len(flatten) == 1
    logs = attempt.combine.day_logs
    assert logs[0].trading_day == dt.date(2023, 11, 15) and logs[0].end_balance == 50000.0    # stale: no flatten in it
    assert logs[1].daily_pnl < 0                                                              # it landed on the next day
    assert attempt.combine.final_balance < 50000.0

    market, signals = cached(df, dt.date(2023, 11, 15), rows)
    fast, diffs = compare(df, rows, market, signals, case, [dt.date(2023, 11, 15)])
    assert diffs == []
    assert fast[0].events & fastsim.EV_GAP_FLATTEN and fast[0].events & fastsim.EV_STALE_EOD


def test_known_issue_phantom_sunday_splits_the_night_in_both():
    """E2_prereg section 10, issue 2: a trade on the phantom night resets at midnight in the engine and the simulator."""
    df = flat_market("2023-11-03 09:00", "2023-11-07 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, "2023-11-05 20:35", high=15030.5)      # the first trade reaches its target before midnight
    rows = _rows_at(("2023-11-05 20:30", 1), ("2023-11-06 00:30", -1))
    config = PassLabConfig(500, 3.0, 1, None, False, 0.55, "first_signal")     # max 1 a day, yet both trade
    case = ParityCase("MNQ", "A", None, config)
    market, signals = cached(df, dt.date(2023, 11, 3), rows)
    fast, diffs = compare(df, rows, market, signals, case, [dt.date(2023, 11, 6)])
    assert diffs == []
    assert fast[0].fills["n_entries"] == 2
    assert fast[0].events & fastsim.EV_PHANTOM_CROSSED and fast[0].events & fastsim.EV_PHANTOM_TRADE


def test_target_hit_then_a_later_consistency_pass():
    """One 3R win on 30 MES clears the target but is all from one day, so it is held back by the consistency
    line; a second win a day later dilutes it and the attempt passes."""
    df = flat_market("2023-03-06 18:00", "2023-03-09 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, "2023-03-07 09:05", high=15030.5)          # entered 09:01 at 15000.25: TP at 15030.25, about +$4,461
    _set(df, "2023-03-08 09:05", high=15030.5)
    rows = _rows_at(("2023-03-07 09:00", 1), ("2023-03-08 09:00", 1))
    config = PassLabConfig(1500, 3.0, 1, None, False, 0.55, "first_signal")
    market, signals = cached(df, dt.date(2023, 3, 7), rows)
    fast, diffs = compare(df, rows, market, signals, ParityCase("MES", "A", None, config), [dt.date(2023, 3, 7)])
    assert diffs == []
    assert fast[0].status == "passed"
    assert fast[0].events & fastsim.EV_DELAYED_CONSISTENCY_PASS


def test_mll_breach_then_a_flatten_overshoot_is_seen_on_the_next_bar():
    """A daily lock whose flatten pushes the balance through the floor fails on the following bar."""
    df = flat_market("2023-03-06 18:00", "2023-03-08 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, "2023-03-07 09:03", low=14960.0, close=14960.0)
    rows = _rows_at(("2023-03-07 09:00", 1))
    config = PassLabConfig(1000, 3.0, 2, None, True, 0.55, "first_signal")
    market, signals = cached(df, dt.date(2023, 3, 7), rows)
    _, diffs = compare(df, rows, market, signals, ParityCase("MNQ", "A", None, config), [dt.date(2023, 3, 7)])
    assert diffs == []


@pytest.mark.needs_data
@pytest.mark.skipif(not merged_path("MNQ", "bars").exists(), reason="the E2 signal cache has not been recorded")
@pytest.mark.parametrize("case", [PARITY_CASES[1], PARITY_CASES[4]], ids=lambda c: c.config.id)
def test_real_legs_on_real_bars_match_the_simulator_over_a_short_window(case):
    """The gate's small version of the parity job: real data, real legs, 3 days from 2 start dates."""
    df = load_in_sample(case.symbol)
    days = trading_days(df, SESSIONS)
    bars, signals = load_merged(case.symbol)
    market = make_market(bars)
    starts = attempt_start_dates(days)[::400]
    ends = [attempt_window_end(days, s, SESSIONS, 3) for s in starts]
    first_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(s, "globex_reopen", SESSIONS).value) for s in starts])
    end_bars = np.array([np.searchsorted(market.ts_ns, e.value) for e in ends])
    fast = fast_outcomes(market, signals, case, first_bars, end_bars, CONTRACTS, RULES, 1)

    def factory():
        return build_policy(case.config, case.symbol, case.strategy, CONTRACTS, RULES, SESSIONS, case.null_seed)

    for start, end, row in zip(starts, ends, fast):
        assert differences(engine_outcome(df, case, start, end, factory, CONTRACTS, RULES, SESSIONS, 1), row) == []


# ---- a real 60-day timeout: the real sample reached only one (docs/experiments/E2_parity.md) ---------------------

def _timeout_market():
    """12 full weeks plus 3 days past them, across the 2023-03-12 spring change. No phantom night falls inside, so
    wall-clock days and engine labels agree and the horizon is exactly 60 of both."""
    df = flat_market("2023-01-08 18:00", "2023-04-06 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    days = trading_days(df, SESSIONS)
    return df, days, days[1], attempt_window_end(days, days[1], SESSIONS, HORIZON_TRADING_DAYS)


def _carry_state_to_the_horizon(df: pd.DataFrame, days: List[dt.date]) -> Dict[int, List[tuple]]:
    """Every long, $1,000 risk, so 50 MNQ. The account trails, hits the target without meeting consistency, freezes
    and locks, and only ever carries that state forward: nothing here ends the attempt inside 60 days."""
    def at(i: int, hhmm: str) -> str:
        """Trading day i of the attempt, which starts on days[1]."""
        return f"{days[1 + i].isoformat()} {hhmm}"

    def small_win_by_the_flat_time(i: int) -> tuple:
        _set(df, at(i, "16:09"), close=15005.0, high=15005.25)
        return (at(i, "09:00"), 1, 10.0)

    entries = [
        small_win_by_the_flat_time(3),                # EOD above the start: the floor trails
        (at(10, "09:00"), 1, 10.0),                   # 3R: past the $3,000 target, all from one day, so no pass
        (at(20, "09:00"), 1, 8.0),                    # stopped out, then the next trade locks the day while open
        (at(20, "09:30"), 1, 10.0),
        small_win_by_the_flat_time(40),
        small_win_by_the_flat_time(HORIZON_TRADING_DAYS - 1),      # on the last day inside the window
        (at(HORIZON_TRADING_DAYS, "09:00"), 1, 10.0),              # the day after it: must not count
    ]
    _set(df, at(10, "09:05"), high=15030.5)
    _set(df, at(20, "09:05"), low=14992.0)
    _set(df, at(20, "09:35"), low=14997.0, close=14997.0)
    _set(df, at(HORIZON_TRADING_DAYS, "09:05"), high=15030.5)
    return {pd.Timestamp(t, tz="America/New_York").tz_convert("UTC").value: [(0, side, sl)] for t, side, sl in entries}


@pytest.mark.parametrize("scenario", ["carries_state", "never_trades"])
def test_a_real_60_day_timeout_matches_the_engine(scenario):
    df, days, start, end = _timeout_market()
    rows = _carry_state_to_the_horizon(df, days) if scenario == "carries_state" else {}
    assert end < df.index[-1]       # bars exist past the horizon, so the window itself is what stops the attempt
    config = PassLabConfig(1000, 3.0, 2, None, True, 0.55, "first_signal")
    case = ParityCase("MNQ", "A", None, config)
    market, signals = cached(df, days[0], rows)

    def factory():
        return PassLabPolicy(Scripted(rows, "MNQ"), config, CONTRACTS["MNQ"].point_value, max_micros(rules_for(config, RULES)), HOLDING)

    def fast_until(stop_ns: int):
        first = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(start, "globex_reopen", SESSIONS).value)])
        return fast_outcomes(market, signals, case, first, np.array([np.searchsorted(market.ts_ns, stop_ns)]), CONTRACTS, RULES, 1)[0]

    engine = engine_outcome(df, case, start, end, factory, CONTRACTS, RULES, SESSIONS, 1)
    fast = fast_until(end.value)
    assert differences(engine, fast) == []
    assert engine.balance == fast.balance       # the job's "bit-identical" count, which the tolerance would hide

    # It really is a timeout, on the engine as well as the simulator.
    assert engine.status == fast.status == "incomplete"
    assert engine.fail_reason is None and engine.end_ts_ns is None
    assert engine.n_days == fast.n_days == HORIZON_TRADING_DAYS

    if scenario == "never_trades":
        assert fast.fills["n_entries"] == 0 and fast.balance == RULES.start_balance
        return
    assert fast.fills["n_entries"] == 6
    assert fast.fills["n_tp"] == 1 and fast.fills["n_sl"] == 1 and fast.fills["n_lock"] == 1 and fast.fills["n_close"] == 3
    for event in (fastsim.EV_TARGET_HIT, fastsim.EV_DLL_LOCK_WITH_POSITION, fastsim.EV_FLAT_END_FLATTEN):
        assert fast.events & event
    assert not fast.events & fastsim.EV_DELAYED_CONSISTENCY_PASS
    assert fast.balance < RULES.start_balance + RULES.profit_target
    # The horizon decided this: with the day after it, the same attempt passes.
    assert fast_until(int(market.ts_ns[-1]) + 1).status == "passed"


# ---- the parity job's clean marker ------------------------------------------------------------------------------

STAGE_2_ATTEMPTS = 480
CRASH_AT = 405


def _record(i: int, diffs=()) -> dict:
    start = dt.date(2022, 1, 1) + dt.timedelta(days=i)
    return {"case": i % 12, "start": start.isoformat(), "horizon": 60, "why": "stage_2", "diffs": list(diffs)}


def _expected(n: int) -> Counter:
    return Counter(_key(r["case"], dt.date.fromisoformat(r["start"]), r["horizon"], r["why"]) for r in map(_record, range(n)))


def _write_records(path, rows, tail: str = "") -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows) + tail, encoding="utf-8")


def _other_stages_clean(tmp_path) -> List[dict]:
    audits = []
    for stage, n in (("1", 120), ("targeted", 660)):
        path = tmp_path / f"{stage}.jsonl"
        _write_records(path, [_record(i) for i in range(n)])
        audits.append(audit_stage(stage, _expected(n), path))
    return audits


def test_the_clean_marker_is_written_when_every_expected_record_is_there(tmp_path):
    path, marker = tmp_path / "2.jsonl", tmp_path / "done.txt"
    _write_records(path, [_record(i) for i in range(STAGE_2_ATTEMPTS)])
    problems = write_marker([*_other_stages_clean(tmp_path), audit_stage("2", _expected(STAGE_2_ATTEMPTS), path)], marker)
    assert problems == []
    assert marker.read_text(encoding="utf-8") == "all stages clean: stage 1 120 of 120, stage targeted 660 of 660, stage 2 480 of 480\n"


def test_the_2026_11_03_crash_cannot_write_a_clean_marker(tmp_path):
    """405 of 480 records, a process that reported success, a summary that agrees with itself, and the marker the
    crash left in place. The job's own numbers are not consulted, so none of that helps."""
    path, marker = tmp_path / "2.jsonl", tmp_path / "done.txt"
    _write_records(path, [_record(i) for i in range(CRASH_AT)])
    (tmp_path / "2.summary.json").write_text(json.dumps({"planned": CRASH_AT, "done": CRASH_AT, "mismatches": 0}), encoding="utf-8")
    marker.write_text("all stages clean \n", encoding="utf-8")

    audit = audit_stage("2", _expected(STAGE_2_ATTEMPTS), path)
    problems = write_marker([*_other_stages_clean(tmp_path), audit], marker)

    assert (audit["records"], audit["expected"], audit["missing"]) == (405, 480, 75)
    assert problems == ["stage 2: 405 records of 480 expected, 75 missing"]
    assert marker.read_text(encoding="utf-8") == "NOT DONE\nstage 2: 405 records of 480 expected, 75 missing\n"


@pytest.mark.parametrize("rows, tail, wanted", [
    pytest.param(None, "", "480 missing", id="no records at all"),
    pytest.param([_record(i) for i in range(480)] + [_record(0)], "", "1 not_expected", id="a duplicate"),
    pytest.param([_record(i) for i in range(481)], "", "1 not_expected", id="a record from nothing planned"),
    pytest.param([_record(i) for i in range(480)], '{"case": 1, "start": "2022', "1 unreadable", id="a half-written last line"),
    pytest.param([_record(i, ["n_days: engine 60 vs fast 59"] if i == 7 else ()) for i in range(480)], "", "1 mismatches", id="a mismatch"),
])
def test_anything_but_the_exact_records_blocks_the_marker(tmp_path, rows, tail, wanted):
    path, marker = tmp_path / "2.jsonl", tmp_path / "done.txt"
    if rows is not None:
        _write_records(path, rows, tail)
    problems = write_marker([*_other_stages_clean(tmp_path), audit_stage("2", _expected(STAGE_2_ATTEMPTS), path)], marker)
    assert len(problems) == 1 and wanted in problems[0]
    assert "all stages clean" not in marker.read_text(encoding="utf-8")


def test_a_duplicate_cannot_stand_in_for_a_lost_record(tmp_path):
    path, marker = tmp_path / "2.jsonl", tmp_path / "done.txt"
    _write_records(path, [_record(i) for i in range(479)] + [_record(0)])    # 480 lines, and the count alone looks right
    audit = audit_stage("2", _expected(STAGE_2_ATTEMPTS), path)
    assert audit["records"] == audit["expected"] == 480
    assert write_marker([*_other_stages_clean(tmp_path), audit], marker) == ["stage 2: 480 records of 480 expected, 1 missing, 1 not_expected"]


def test_a_stage_that_was_never_audited_blocks_the_marker(tmp_path):
    marker = tmp_path / "done.txt"
    assert write_marker(_other_stages_clean(tmp_path), marker) == ["stage 2: not audited"]
    assert "all stages clean" not in marker.read_text(encoding="utf-8")


def test_a_stage_that_expects_nothing_checks_nothing_so_it_is_not_clean(tmp_path):
    marker = tmp_path / "done.txt"
    audits = [*_other_stages_clean(tmp_path), audit_stage("2", Counter(), tmp_path / "2.jsonl")]
    assert write_marker(audits, marker) == ["stage 2: 0 records of 0 expected, nothing was expected, so nothing was checked"]


def test_a_stage_exits_clean_only_with_every_attempt_done_and_no_mismatch():
    assert summary_ok({"planned": 480, "done": 480, "mismatches": 0})
    assert not summary_ok({"planned": 480, "done": 405, "mismatches": 0})
    assert not summary_ok({"planned": 480, "done": 480, "mismatches": 1})


@pytest.mark.needs_data
@pytest.mark.skipif(not merged_path("MNQ", "bars").exists(), reason="the E2 signal cache has not been recorded")
@pytest.mark.parametrize("stage, attempts", [("1", 120), ("2", 480), ("targeted", 660)])
def test_the_expected_records_are_the_pre_registered_sample(stage, attempts):
    """12 cases x 10, x 40, and x 55 calendar events, from the data and cases alone."""
    expected = expected_records(stage)
    assert sum(expected.values()) == attempts
    assert max(expected.values()) == 1


def test_vector_null_flips_equal_the_policys():
    ts = np.array([1_700_000_000_000_000_000 + i * 60_000_000_000 for i in range(500)], dtype=np.int64)
    for seed in (0, 3, 19):
        wanted = [null_side(seed, int(t)).sign for t in ts]
        assert list(null_sides(seed, ts)) == wanted


def test_skipping_bars_changes_nothing_compared_with_walking_every_bar():
    """Put a signal on every bar: no jump can happen while a signal is due, so this is the slow path. Then the
    same market with the signals thinned must agree with the engine too (the jumps are exercised above)."""
    df = walk("2024-03-04 00:00:00", 6, 11, scale=1.0)
    rows = {ts.value: [(0, 1 if i % 2 else -1, 10.0)] for i, ts in enumerate(df.index)}
    market, signals = cached(df, dt.date(2024, 3, 5), rows)
    case = ParityCase("MNQ", "A", None, PassLabConfig(250, 1.0, 2, None, True, 0.55, "first_signal"))
    _, diffs = compare(df, rows, market, signals, case, [dt.date(2024, 3, 5)])
    assert diffs == []
