"""A2 on the synthetic market: no look-ahead (truncation and scramble), and that it trades on both sides and leaves
every way out, so the checks are not empty. The planted-leak check, which needs a controlled future, is in
tests/test_overnight_sweep.py."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Side
from propbt.research.a1 import limits_off
from propbt.strategy.overnight_sweep import (
    OvernightSweepConfig,
    OvernightSweepReclaim,
    a2_prop_rules,
)

pytestmark = pytest.mark.synthetic

CONFIG = OvernightSweepConfig()


class Recording:
    def __init__(self, inner):
        self.inner, self.calls = inner, {}

    def on_bar(self, state):
        orders = self.inner.on_bar(state)
        self.calls[state.bar.ts] = tuple(orders)
        return orders


def run(df, strategy=None):
    recording = Recording(strategy or OvernightSweepReclaim(CONFIG, load_contracts()["MNQ"]))
    result = run_backtest(
        df, symbol="MNQ", strategy=recording, contracts=load_contracts(),
        prop_rules_config=a2_prop_rules(limits_off(load_prop_rules()), CONFIG), sessions_config=load_sessions(),
        slippage_ticks=load_execution().slippage_ticks,
    )
    return recording.calls, result.fills


def through(t, calls, fills):
    return {ts: o for ts, o in calls.items() if ts <= t}, [f for f in fills if f.ts <= t]


@pytest.fixture(scope="module")
def week(mnq):
    df = mnq.loc["2023-03-06":"2023-03-17"]      # two weeks around the US spring DST change (2023-03-12)
    calls, fills = run(df)
    entries = [f.ts for f in fills if f.fill_type is FillType.ENTRY]
    assert len(entries) >= 3 and any(calls.values())
    return df, calls, fills, entries


def cut_points(df, calls, entries):
    """Around every entry, and the first two bars that decided anything each day."""
    cuts = set()
    for ts in entries:
        p = df.index.get_loc(ts)
        cuts.update(df.index[p - 2: p + 2])
    decided = pd.Series([ts for ts, o in calls.items() if o])
    cuts.update(decided.groupby(decided.dt.date).head(2))
    return sorted(cuts)


def test_decisions_and_fills_on_truncated_data_equal_those_on_the_full_week(week):
    df, calls, fills, entries = week
    for t in cut_points(df, calls, entries):
        assert through(t, *run(df.loc[:t])) == through(t, calls, fills), f"truncated at {t}"


def test_scrambling_every_bar_after_t_changes_nothing_at_or_before_t(week):
    df, calls, fills, entries = week
    rng = np.random.default_rng(41)
    for t in cut_points(df, calls, entries)[::2]:
        p = df.index.get_loc(t)
        garbage = df.copy()
        factor = 1 + rng.uniform(-0.04, 0.04, len(df) - p - 1)
        for column in ("open", "high", "low", "close"):
            garbage.iloc[p + 1:, garbage.columns.get_loc(column)] = df[column].iloc[p + 1:].to_numpy() * factor
        assert through(t, *run(garbage)) == through(t, calls, fills), f"scrambled after {t}"


def test_a2_trades_both_sides_and_leaves_every_way_out_on_the_synthetic_market(mnq):
    _, fills = run(mnq)
    trades = [f for f in fills if f.fill_type is not FillType.ENTRY]
    assert {f.fill_type for f in trades} >= {FillType.STOP_LOSS, FillType.TAKE_PROFIT, FillType.SESSION_CLOSE_FLATTEN}
    assert {f.side for f in fills if f.fill_type is FillType.ENTRY} == {Side.LONG, Side.SHORT}
    days = {f.ts.tz_convert("America/New_York").date() for f in fills if f.fill_type is FillType.ENTRY}
    assert len(days) > 20
