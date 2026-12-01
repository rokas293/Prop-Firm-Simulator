"""No look-ahead on the synthetic market: the ports of tests/test_causality.py's pinned-window checks.

The originals pin UTC windows around trades that exist only in the licensed bars (14:26-14:38, 21:16-21:30 on
2023-03-07; the same on 2022-10-12) and fail on any other market. These keep the harness (`_run`,
`_assert_same_through`, `_check_truncation`, the planted `HistoryLeak`) and the assertions, and change only where
the windows are: they are DISCOVERED, as +-6 bars around the first NY-open continuation decision and the first
mean-reversion decision of the day's full run. The same non-vacuity checks apply (both legs decide inside the
windows, and some bars decide nothing). 2023-03-07 is EST (NY anchor 14:30Z); 2023-03-14, after the
2023-03-12 spring change, is EDT (13:30Z), standing in for the original's 2022-10-12.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tests.test_causality import (
    Run,
    _assert_same_through,
    _check_truncation,
    _day_frame,
    _run,
    leaky_legs,
    real_legs,
)

pytestmark = pytest.mark.synthetic

DAYS = [("2023-03-07", "2023-03-07 22:00"), ("2023-03-14", "2023-03-14 21:00")]   # (trading day, 17:00 ET in UTC)
WIDTH = 6


def discover(full: Run, df: pd.DataFrame, width: int = WIDTH) -> list[pd.Timestamp]:
    """The bars within `width` of the first NY-open continuation decision and of the first mean-reversion one."""
    first: dict[str, pd.Timestamp] = {}
    for ts, seen in full.calls.items():
        for o in seen.orders:
            first.setdefault(o.reason, ts)
    assert {k.split(":")[0] for k in first} >= {"continuation", "mean_reversion"}, sorted(first)
    picks = [first["continuation:ny"], min(ts for k, ts in first.items() if k.startswith("mean_reversion"))]
    out: set[pd.Timestamp] = set()
    for ts in picks:
        p = df.index.get_loc(ts)
        out.update(df.index[max(0, p - width): p + width + 1])
    return sorted(out)


@pytest.mark.parametrize("trading_day,end_utc", DAYS, ids=[d[0] for d in DAYS])
def test_decision_at_every_bar_given_truncated_data_equals_given_the_full_dataset(mnq, trading_day, end_utc):
    df, start = _day_frame(mnq, trading_day, end_utc)
    full = _run(df, real_legs, start)
    ts_list = discover(full, df)
    assert len(ts_list) >= 20

    _check_truncation(df, ts_list, real_legs, start)

    decided = {ts for ts in ts_list if full.calls.get(ts) and full.calls[ts].orders}
    assert len(decided) >= 2
    reasons = {o.reason.split(":")[0] for ts in decided for o in full.calls[ts].orders}
    assert {"continuation", "mean_reversion"} <= reasons
    assert any(not full.calls[ts].orders for ts in ts_list if ts in full.calls)


def test_scrambling_every_bar_after_t_changes_nothing_at_or_before_t_on_an_edt_day(mnq):
    df, start = _day_frame(mnq, "2023-03-14", "2023-03-14 21:00")
    full = _run(df, real_legs, start)
    rng = np.random.default_rng(20261013)
    decision_bars = [ts for ts, s in full.calls.items() if s.orders]
    assert decision_bars
    cuts = []
    for ts in decision_bars[:4]:
        p = df.index.get_loc(ts)
        cuts += [df.index[p - 1], ts]
    cuts += [df.index[i] for i in rng.integers(100, len(df) - 5, size=4)]
    for t in cuts:
        p = df.index.get_loc(t)
        garbage = df.copy()
        n = len(garbage) - p - 1
        for col in ("open", "high", "low", "close"):
            garbage.iloc[p + 1:, garbage.columns.get_loc(col)] = df[col].iloc[p + 1:].to_numpy() * (1 + rng.uniform(-0.04, 0.04, n))
        garbage.iloc[p + 1:, garbage.columns.get_loc("volume")] = rng.integers(1, 5000, n).astype("uint64")
        _assert_same_through(t, full, _run(garbage, real_legs, start), f"scramble after {t}")


def test_the_harness_detects_a_leak(mnq):
    """An engine that handed strategies the whole frame (instead of bars[:i+1]) must be caught by the same
    truncation check that passes for the real engine."""
    df, start = _day_frame(mnq, "2023-03-07", "2023-03-07 22:00")
    full = _run(df, real_legs, start)
    ts_list = discover(full, df)
    with pytest.raises(AssertionError):
        _check_truncation(df, ts_list, leaky_legs, start)
