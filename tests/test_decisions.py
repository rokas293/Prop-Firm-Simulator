"""Decision records (FXR_V2_SPEC.md section 8, G10b), engine side.

1. RECORDING CHANGES NOTHING. A run with a recorder attached books exactly the fills,
   rejections, equity log and verdict of the same run without one (`==`, no tolerance).
   The recorded reference of the unmodified engine (test_engine_golden_g10.py) stays the
   gate for the default path; this pins that attaching the log cannot move a number.

2. RECORDS ARE CAUSAL. Each record is built from `state.history`, so what a record says at
   bar t equals what it says when the data is cut off at t, and when every bar after t is
   garbage -- the same truncation / scramble harness as tests/test_causality.py. A planted
   leak (a strategy handed the whole frame) must be caught by the same comparison.

3. COVERAGE. A real window produces every kind (entry, skip, exit) and the skip reasons the
   legs can give; the small cases (no fair value, a tie) are built by hand.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_data_paths, load_execution, load_prop_rules, load_sessions
from propbt.data.loader import load_ohlcv
from propbt.data.sessions import session_anchor_utc, tag_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.decisions import DecisionLog
from propbt.strategy.combined import build_combined_strategy_factory
from propbt.strategy.session_open import (
    ContinuationConfig, MeanReversionConfig, SessionOpenContinuation, consolidation_reading,
    is_consolidating, load_session_open_config,
)
from tests.engine_golden import STRATEGY_YAML
from tests.test_session_open import build_states, ny_bars

SESS = load_sessions()


@pytest.fixture(scope="module")
def mnq() -> pd.DataFrame:
    paths = load_data_paths()
    if "MNQ" not in paths or not paths["MNQ"].exists():
        pytest.skip("MNQ data file not present")
    return load_ohlcv("MNQ")


def _cfg():
    return dataclasses.replace(load_session_open_config(str(STRATEGY_YAML)), symbol="MNQ")


def _run(df: pd.DataFrame, start: pd.Timestamp, *, record: bool, leaky: bool = False, strategy=None):
    log = DecisionLog() if record else None
    strat = strategy or build_combined_strategy_factory(_cfg(), SESS, None, recorder=log)()
    if leaky:
        strat = HistoryLeak(strat, tag_sessions(df, SESS))
    res = run_backtest(
        df, symbol="MNQ", strategy=strat, contracts=load_contracts(), prop_rules_config=load_prop_rules(),
        sessions_config=SESS, slippage_ticks=load_execution().slippage_ticks, trading_start_ts=start,
        decisions=log,
    )
    return res, log


class HistoryLeak:
    """A planted bug: the wrapped strategy is handed the WHOLE frame as `history`."""

    def __init__(self, inner, frame):
        self.inner, self.frame = inner, frame

    def on_bar(self, state):
        return self.inner.on_bar(dataclasses.replace(state, history=self.frame))


def _day_frame(mnq: pd.DataFrame, trading_day: str, end_utc: str) -> Tuple[pd.DataFrame, pd.Timestamp]:
    reopen = session_anchor_utc(dt.date.fromisoformat(trading_day), "globex_reopen", SESS)
    return mnq.loc[reopen - pd.Timedelta(minutes=90): pd.Timestamp(end_utc, tz="UTC")], reopen


def _unix(ts: pd.Timestamp) -> int:
    return int(ts.value // 1_000_000_000)


# ---- 1. recording changes nothing ---------------------------------------------------------------

@pytest.mark.needs_data
def test_recording_decisions_changes_not_one_fill_rejection_or_number(mnq):
    df = mnq.loc["2023-03-06 20:00":"2023-03-10 22:00"]
    start = df.index[0]
    plain, _ = _run(df, start, record=False)
    logged, log = _run(df, start, record=True)

    assert logged.fills == plain.fills
    assert logged.rejections == plain.rejections
    assert logged.equity_log == plain.equity_log
    assert logged.equity_curve == plain.equity_curve
    assert logged.combine == plain.combine
    assert len(plain.fills) >= 20 and log.counts()["entry"] >= 8


@pytest.mark.needs_data
def test_a_leg_without_a_recorder_never_touches_one(mnq):
    """The default path: no recorder object anywhere, same fills."""
    df = mnq.loc["2023-03-07 20:00":"2023-03-08 22:00"]
    res, log = _run(df, df.index[0], record=False)
    assert log is None and res.fills


# ---- 2. causality of the records ----------------------------------------------------------------

def _view(rec: dict, *, fill_known: bool) -> dict:
    """The part of a record that exists at decision time (the fill is learned a bar later)."""
    drop = set() if fill_known else {"execution", "trade_key"}
    return {k: v for k, v in rec.items() if k not in drop}


def _assert_records_same_through(t: pd.Timestamp, full: DecisionLog, other: DecisionLog, what: str) -> None:
    tt = _unix(t)
    want = {r["id"]: r for r in full.records if r["time"] <= tt}
    got = {r["id"]: r for r in other.records if r["time"] <= tt}
    assert set(got) == set(want), f"{what}: the records through {t} differ ({sorted(set(got) ^ set(want))[:3]})"
    for rid, rec in got.items():
        known = rec["time"] < tt          # an entry decided at t fills at t+1: not yet known at t
        assert _view(rec, fill_known=known) == _view(want[rid], fill_known=known), f"{what}: record {rid} differs"


PINNED = [
    ("2023-03-07", "2023-03-07 22:00", [("14:26", "14:38"), ("21:16", "21:30")]),
    ("2022-10-12", "2022-10-12 21:10", [("13:26", "13:38"), ("20:48", "21:00")]),
]


def _window_bars(df: pd.DataFrame, end: str, lo: str, hi: str) -> List[pd.Timestamp]:
    date = end[:10]
    a, b = pd.Timestamp(f"{date} {lo}", tz="UTC"), pd.Timestamp(f"{date} {hi}", tz="UTC")
    return [t for t in df.index if a <= t <= b]


@pytest.mark.needs_data
@pytest.mark.parametrize("day,end,windows", PINNED, ids=[p[0] for p in PINNED])
def test_every_record_given_truncated_data_equals_the_one_given_the_full_dataset(mnq, day, end, windows):
    df, start = _day_frame(mnq, day, end)
    _, full = _run(df, start, record=True)
    ts_list = [t for lo, hi in windows for t in _window_bars(df, end, lo, hi)]
    assert len(ts_list) >= 20

    in_windows = [r for r in full.records if pd.Timestamp(r["time"], unit="s", tz="UTC") in set(ts_list)]
    kinds = {r["kind"] for r in in_windows}
    assert "entry" in kinds, "the pinned windows must hold decisions to be causal about"

    for t in ts_list:
        _, cut = _run(df.loc[:t], start, record=True)
        _assert_records_same_through(t, full, cut, "truncation")


@pytest.mark.needs_data
@pytest.mark.parametrize("day,end,windows", PINNED, ids=[p[0] for p in PINNED])
def test_scrambling_every_bar_after_t_changes_no_record_at_or_before_t(mnq, day, end, windows):
    df, start = _day_frame(mnq, day, end)
    _, full = _run(df, start, record=True)
    rng = np.random.default_rng(20261014)
    decided = [pd.Timestamp(r["time"], unit="s", tz="UTC") for r in full.records if r["kind"] in ("entry", "skip")]
    assert decided
    cuts = []
    for ts in decided[:4]:
        p = df.index.get_loc(ts)
        cuts += [df.index[p - 1], ts]
    cuts += [df.index[i] for i in rng.integers(100, len(df) - 5, size=3)]
    for t in cuts:
        p = df.index.get_loc(t)
        garbage = df.copy()
        n = len(garbage) - p - 1
        for col in ("open", "high", "low", "close"):
            garbage.iloc[p + 1:, garbage.columns.get_loc(col)] = df[col].iloc[p + 1:].to_numpy() * (1 + rng.uniform(-0.04, 0.04, n))
        garbage.iloc[p + 1:, garbage.columns.get_loc("volume")] = rng.integers(1, 5000, n).astype("uint64")
        _, scrambled = _run(garbage, start, record=True)
        _assert_records_same_through(t, full, scrambled, f"scramble after {t}")


@pytest.mark.needs_data
def test_the_record_check_detects_a_leak(mnq):
    """A strategy that is handed the whole frame writes records that depend on the
    future (its ATR context reads the frame's last rows); the same comparison must fail."""
    df, start = _day_frame(mnq, "2023-03-07", "2023-03-07 22:00")
    _, full = _run(df, start, record=True, leaky=True)
    ts_list = _window_bars(df, "2023-03-07 22:00", "14:28", "14:36")
    with pytest.raises(AssertionError):
        for t in ts_list:
            _, cut = _run(df.loc[:t], start, record=True, leaky=True)
            _assert_records_same_through(t, full, cut, "leaky truncation")


# ---- 3. coverage and content --------------------------------------------------------------------

@pytest.fixture(scope="module")
def two_weeks(mnq):
    df = mnq.loc["2023-03-06 20:00":"2023-03-17 22:00"]
    res, log = _run(df, df.index[0], record=True)
    return df, res, log


@pytest.mark.needs_data
def test_a_real_window_produces_entries_skips_and_exits_with_their_reasons(two_weeks):
    _, res, log = two_weeks
    counts = log.counts()
    assert counts["entry"] >= 30 and counts["skip"] >= 30 and counts["exit"] >= 20
    codes = {r["code"] for r in log.records}
    assert {"continuation_entry", "mean_reversion_entry", "no_consolidation", "session_cap"} <= codes
    assert {"stop_loss", "take_profit"} <= codes
    assert len({r["id"] for r in log.records}) == len(log.records)
    for r in log.records:
        assert r["label"] and r["short"]
        json.dumps(r)                                            # persisted as JSON
        if r["kind"] != "exit":
            assert r["inputs"], r["id"]


@pytest.mark.needs_data
def test_every_entry_is_completed_by_what_the_broker_did(two_weeks):
    _, res, log = two_weeks
    entries = [r for r in log.records if r["kind"] == "entry"]
    fills = [f for f in res.fills if f.fill_type.value == "entry"]
    filled = [r for r in entries if r["execution"]["status"] == "filled"]
    rejected = [r for r in entries if r["execution"]["status"] == "rejected"]
    assert len(filled) == len(fills)
    assert len(rejected) == len(res.rejections)
    assert len(filled) + len(rejected) + sum(r["execution"]["status"] == "pending" for r in entries) == len(entries)
    by_time = {r["time"]: r for r in filled}
    for f in fills:
        r = by_time[_unix(f.order_ts)]
        assert r["execution"]["price"] == f.price and r["execution"]["time"] == _unix(f.ts)
        assert r["execution"]["sl_price"] == f.sl_price and r["execution"]["tp_price"] == f.tp_price
        assert r["trade_key"] == f"bot:{_unix(f.ts)}"
        assert _unix(f.ts) > r["time"], "an entry fills AFTER the bar it was decided on"
    # every exit fill has an exit record, linked to its entry, at the bar it happened
    exits = [r for r in log.records if r["kind"] == "exit"]
    assert len(exits) == len([f for f in res.fills if f.fill_type.value != "entry"])
    ids = {r["id"] for r in entries}
    assert all(r["exit"]["entry_id"] in ids for r in exits)


@pytest.mark.needs_data
def test_a_skip_names_the_numbers_it_was_judged_on(two_weeks):
    _, _, log = two_weeks
    skip = next(r for r in log.records if r["code"] == "no_consolidation")
    keys = {i["key"] for i in skip["inputs"]}
    assert {"close", "break_level", "swing_high", "swing_low", "compression", "compression_threshold", "volume_ratio"} <= keys
    assert any(l["role"] == "bos" for l in skip["levels"])
    assert "not consolidated" in skip["label"] and "skipped" in skip["label"]
    cap = next(r for r in log.records if r["code"] == "session_cap")
    assert "session cap reached" in cap["label"]
    entry = next(r for r in log.records if r["code"] == "continuation_entry")
    assert {"fair_value", "spike_size", "spike_direction", "observation_window", "atr_14"} <= {i["key"] for i in entry["inputs"]}
    assert entry["order"]["sl_points"] > 0 and entry["order"]["rr"] in (1.0, 1.5, 2.0)


@pytest.mark.needs_data
def test_the_consolidation_reading_agrees_with_the_rule_it_explains(two_weeks):
    """The display numbers are computed beside the rule, so pin that they cannot disagree
    with it: at every recorded break, `is_consolidating` equals the record's verdict."""
    df, _, log = two_weeks
    cfg = _cfg().mean_reversion
    tagged = tag_sessions(df, SESS)
    checked = 0
    for r in log.records:
        if r["leg"] != "mean_reversion" or r["code"] not in ("no_consolidation", "mean_reversion_entry"):
            continue
        t = pd.Timestamp(r["time"], unit="s", tz="UTC")
        day = dt.date.fromisoformat(r["trading_day"])
        anchor = session_anchor_utc(day, r["session"], SESS)
        bars = tagged.loc[anchor:t]
        verdict = is_consolidating(bars.iloc[:-1], cfg)
        assert verdict == (r["code"] == "mean_reversion_entry")
        reading = consolidation_reading(bars.iloc[:-1], cfg)
        inputs = {i["key"]: i["value"] for i in r["inputs"]}
        assert inputs["compression"] == reading["compression"]
        checked += 1
        if checked >= 60:
            break
    assert checked >= 20


# ---- the small cases ----------------------------------------------------------------------------

def _cont(window: int = 1, method: str = "close_vs_fair_value"):
    return ContinuationConfig(sessions=("ny",), direction_method=method, observation_window_minutes=window,
                              contracts=1, sl_points=10, rr=1.5)


def test_a_tie_is_recorded_as_a_skip_with_its_reason():
    df = ny_bars("2025-03-11", [(-1, 5000, 5000, 5000, 5000), (0, 5000, 5005, 4995, 5000)])
    log = DecisionLog()
    strat = SessionOpenContinuation(_cont(), SESS, log)
    states = build_states(df, "MES", SESS)
    strat.on_bar(states[0])
    assert strat.on_bar(states[1]) == []
    [rec] = log.records
    assert (rec["kind"], rec["code"], rec["leg"], rec["session"]) == ("skip", "no_clear_spike", "continuation", "ny")
    assert rec["label"].startswith("NY open · no clear spike") and rec["time"] == _unix(df.index[1])
    vals = {i["key"]: i["value"] for i in rec["inputs"]}
    assert vals["fair_value"] == 5000.0 and vals["spike_size"] == 0.0 and vals["spike_direction"] == "none"


def test_no_prior_bar_is_recorded_as_a_skip():
    df = ny_bars("2025-03-11", [(0, 5000, 5010, 4998, 5005)])      # the anchor bar is the first bar held
    log = DecisionLog()
    strat = SessionOpenContinuation(_cont(), SESS, log)
    assert strat.on_bar(build_states(df, "MES", SESS)[0]) == []
    [rec] = log.records
    assert rec["code"] == "no_fair_value" and rec["kind"] == "skip"


def test_an_entry_record_carries_the_order_and_waits_for_its_fill():
    df = ny_bars("2025-03-11", [(-1, 5000, 5000, 5000, 5000), (0, 5000, 5010, 4998, 5005)])
    log = DecisionLog()
    strat = SessionOpenContinuation(_cont(), SESS, log)
    states = build_states(df, "MES", SESS)
    strat.on_bar(states[0])
    [order] = strat.on_bar(states[1])
    [rec] = log.records
    assert rec["kind"] == "entry" and rec["execution"] == {"status": "pending"}
    assert rec["order"] == {"side": "long", "contracts": 1, "sl_points": 10.0, "tp_points": 15.0, "rr": 1.5}
    assert rec["label"] == "NY open · spike up 5.00 pt · continuation long · SL 10 pt / TP 1.5R"
    assert order.reason == "continuation:ny"


def test_ids_are_stable_when_the_same_run_is_replayed():
    df = ny_bars("2025-03-11", [(-1, 5000, 5000, 5000, 5000), (0, 5000, 5010, 4998, 5005)])
    ids = []
    for _ in range(2):
        log = DecisionLog()
        strat = SessionOpenContinuation(_cont(), SESS, log)
        s = build_states(df, "MES", SESS)
        strat.on_bar(s[0])
        strat.on_bar(s[1])
        ids.append([r["id"] for r in log.records])
    assert ids[0] == ids[1] and ids[0]
