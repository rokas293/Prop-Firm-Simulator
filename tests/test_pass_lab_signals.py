"""The signal cache: the same signals however the recording is cut up, no dependence on bars past the
decision, and holding flags that agree with the engine's own restriction functions."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.engine.restrictions import holding_refusal, next_close_after, restrictions_for
from propbt.research.pass_lab.run_signals import month_chunks
from propbt.research.pass_lab.signals import bar_chunk, holding_flags, merge_chunks, record_signals
from tests.conftest import make_ohlcv

RULES = load_prop_rules()
SESSIONS = load_sessions()
CONTRACTS = load_contracts()
HOLDING = restrictions_for(RULES).holding
_NS = 60_000_000_000


def noisy_bars(start: str, days: int, seed: int = 4, volume_cycle: bool = True) -> pd.DataFrame:
    """A random walk on the tick grid, with the 17:00-18:00 ET halt removed and quiet stretches so that
    mean-reversion signals fire too."""
    idx = pd.date_range(start, periods=days * 1440, freq="1min", tz="UTC")
    ny = idx.tz_convert("America/New_York")
    idx = idx[~((ny.hour == 17) | (ny.dayofweek == 5) | ((ny.dayofweek == 6) & (ny.hour < 18)) | ((ny.dayofweek == 4) & (ny.hour >= 17)))]
    rng = np.random.default_rng(seed)
    n = len(idx)
    scale = np.where((np.arange(n) // 45) % 3 == 0, 2.0, 0.5)
    closes = 15000.0 + np.round(np.cumsum(rng.normal(0, scale)) * 4) / 4
    opens = np.concatenate(([closes[0]], closes[:-1]))
    highs = np.maximum(opens, closes) + 0.25
    lows = np.minimum(opens, closes) - 0.25
    vols = 200 - 150 * ((np.arange(n) // 45) % 3 != 0)
    return make_ohlcv(idx, opens, highs, lows, closes, vols)


@pytest.fixture(scope="module")
def bars():
    return noisy_bars("2024-02-26 00:00:00", 14)


def test_the_synthetic_data_fires_both_legs(bars):
    rows = record_signals(bars, "MNQ", dt.date(2024, 2, 27), bars.index[-1] + pd.Timedelta(minutes=1), CONTRACTS, RULES, SESSIONS)
    legs = {r[1] for r in rows}
    assert legs == {0, 1}
    assert {r[3] for r in rows} == {10.0, 8.0}


def test_chunked_and_unchunked_recordings_give_identical_signals(bars):
    end = bars.index[-1] + pd.Timedelta(minutes=1)
    whole = record_signals(bars, "MNQ", dt.date(2024, 2, 27), end, CONTRACTS, RULES, SESSIONS)
    middle = dt.date(2024, 3, 4)
    cut = session_anchor_utc(middle, "globex_reopen", SESSIONS)
    parts = (record_signals(bars, "MNQ", dt.date(2024, 2, 27), cut, CONTRACTS, RULES, SESSIONS)
             + record_signals(bars, "MNQ", middle, end, CONTRACTS, RULES, SESSIONS))
    assert parts == whole


def test_signals_do_not_depend_on_the_start_date(bars):
    end = bars.index[-1] + pd.Timedelta(minutes=1)
    whole = record_signals(bars, "MNQ", dt.date(2024, 2, 27), end, CONTRACTS, RULES, SESSIONS)
    later_start = session_anchor_utc(dt.date(2024, 3, 1), "globex_reopen", SESSIONS)
    later = record_signals(bars, "MNQ", dt.date(2024, 3, 1), end, CONTRACTS, RULES, SESSIONS)
    assert later == [r for r in whole if r[0] >= later_start.value]


def test_a_signal_does_not_change_when_the_future_is_removed(bars):
    end = bars.index[-1] + pd.Timedelta(minutes=1)
    whole = record_signals(bars, "MNQ", dt.date(2024, 2, 27), end, CONTRACTS, RULES, SESSIONS)
    cut = pd.Timestamp(whole[len(whole) // 2][0], tz="UTC") + pd.Timedelta(minutes=1)
    truncated = record_signals(bars.loc[bars.index < cut], "MNQ", dt.date(2024, 2, 27), end, CONTRACTS, RULES, SESSIONS)
    assert truncated == [r for r in whole if r[0] < cut.value]


def test_holding_flags_agree_with_the_engines_own_functions():
    idx = pd.date_range("2023-11-01 00:00:00", periods=14 * 1440, freq="7min", tz="UTC")      # spans the fall-back
    ts_ns = idx.asi8
    flags = holding_flags(ts_ns, HOLDING)
    for i in range(0, len(idx), 3):
        ts = idx[i]
        assert flags["entry_refused"][i] == holding_refusal(HOLDING, ts), ts
        assert flags["decision_blocked"][i] == holding_refusal(HOLDING, ts + pd.Timedelta(minutes=1)), ts
        close = next_close_after(HOLDING, ts)
        assert flags["flat_end"][i] == (ts + pd.Timedelta(minutes=1) >= close), ts
        if i:
            prev_end = idx[i - 1] + pd.Timedelta(minutes=1)
            assert flags["flat_before"][i] == (ts >= next_close_after(HOLDING, prev_end)), ts


def test_flat_end_is_the_1609_bar_and_flat_before_only_when_the_close_is_in_a_gap():
    et = lambda s: pd.Timestamp(s, tz="America/New_York").tz_convert("UTC").value
    ts = np.array([et("2024-03-06 16:08"), et("2024-03-06 16:09"), et("2024-03-06 16:10"), et("2024-03-07 13:00"),
                   et("2024-03-07 18:00")], dtype=np.int64)
    flags = holding_flags(ts, HOLDING)
    assert list(flags["flat_end"]) == [False, True, False, False, False]
    assert list(flags["flat_before"]) == [False, False, False, False, True]    # an early close: 16:10 fell in the gap
    assert list(flags["decision_blocked"]) == [False, True, True, False, False]


def test_bar_chunk_labels_the_phantom_sunday_and_keeps_the_real_day():
    df = noisy_bars("2023-11-03 00:00:00", 5, volume_cycle=False)
    chunk = bar_chunk(df, df.index[0], df.index[-1] + pd.Timedelta(minutes=1), SESSIONS)
    sunday_eve = pd.Timestamp("2023-11-05 20:00", tz="America/New_York").tz_convert("UTC").value
    i = int(np.searchsorted(chunk["ts_ns"], sunday_eve))
    assert chunk["ts_ns"][i] == sunday_eve
    assert chunk["label"][i] == dt.date(2023, 11, 5).toordinal()      # the engine's phantom day
    assert chunk["wall_day"][i] == dt.date(2023, 11, 6).toordinal()   # the real one
    assert chunk["session"][i] == 1                                   # asia


def test_merge_indexes_signals_by_bar_and_refuses_a_signal_off_the_grid(bars):
    start = session_anchor_utc(dt.date(2024, 2, 27), "globex_reopen", SESSIONS)
    end = bars.index[-1] + pd.Timedelta(minutes=1)
    chunk = bar_chunk(bars, start, end, SESSIONS)
    t = chunk["ts_ns"][10]
    chunk.update(sig_ts_ns=np.array([t], dtype=np.int64), sig_leg=np.array([1], dtype=np.int8),
                 sig_side=np.array([-1], dtype=np.int8), sig_sl=np.array([8.0]))
    merged_bars, signals = merge_chunks([chunk], RULES)
    assert signals["bar_i"][0] == 10 and signals["side"][0] == -1
    assert {"flat_end", "flat_before", "entry_refused", "decision_blocked"} <= set(merged_bars)
    chunk["sig_ts_ns"] = np.array([t + 1], dtype=np.int64)
    with pytest.raises(ValueError, match="not a bar"):
        merge_chunks([chunk], RULES)


def test_month_chunks_cover_the_period_without_gaps():
    days = [dt.date(2024, 8, 30), dt.date(2024, 9, 3), dt.date(2024, 9, 30), dt.date(2024, 10, 1), dt.date(2024, 10, 11)]
    chunks = month_chunks(days, SESSIONS)
    assert [c[0] for c in chunks] == ["2024-08", "2024-09", "2024-10"]
    assert chunks[0][2] == session_anchor_utc(dt.date(2024, 9, 3), "globex_reopen", SESSIONS)
    assert chunks[-1][2] == pd.Timestamp("2024-10-13 22:00:00", tz="UTC")
