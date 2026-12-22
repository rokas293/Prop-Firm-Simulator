"""A3, A4 and A5 on the synthetic market: no look-ahead (truncation and scramble) on each, and that each trades both
sides and leaves by stop and by target, so the checks are not empty. The planted-leak check, which needs a controlled
future, is in tests/test_five_minute_strategies.py."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Side
from propbt.eval_lab.screen import registry
from propbt.research.a1 import limits_off
from propbt.strategy.five_minute import flat_prop_rules
from propbt.strategy.prior_day_break import PriorDayBreakConfig, PriorDayBreakRetest
from propbt.strategy.trend_pullback import TrendDayPullback, TrendPullbackConfig
from propbt.strategy.vwap_stretch import VwapStretchConfig, VwapStretchReversion

pytestmark = pytest.mark.synthetic

SPEC = load_contracts()["MNQ"]
# strategy, a window of the synthetic market that holds its first entries (A3 needs 14 earlier sessions first)
STRATEGIES = {
    "a3": (lambda: TrendDayPullback(TrendPullbackConfig(), SPEC), "2023-04-07"),
    "a4": (lambda: VwapStretchReversion(VwapStretchConfig(), SPEC), "2023-03-10"),
    "a5": (lambda: PriorDayBreakRetest(PriorDayBreakConfig(), SPEC), "2023-03-10"),
}


class Recording:
    def __init__(self, inner):
        self.inner, self.calls = inner, {}

    def on_bar(self, state):
        orders = self.inner.on_bar(state)
        self.calls[state.bar.ts] = tuple(orders)
        return orders


def run(df, make):
    recording = Recording(make())
    result = run_backtest(
        df, symbol="MNQ", strategy=recording, contracts=load_contracts(),
        prop_rules_config=flat_prop_rules(limits_off(load_prop_rules()), "15:55"), sessions_config=load_sessions(),
        slippage_ticks=load_execution().slippage_ticks,
    )
    return recording.calls, result.fills


def through(t, calls, fills):
    return {ts: o for ts, o in calls.items() if ts <= t}, [f for f in fills if f.ts <= t]


@pytest.fixture(scope="module", params=sorted(STRATEGIES))
def window(request, mnq):
    make, last_day = STRATEGIES[request.param]
    df = mnq.loc[:last_day]
    calls, fills = run(df, make)
    entries = [f.ts for f in fills if f.fill_type is FillType.ENTRY]
    assert len(entries) >= 1 and any(calls.values()), f"{request.param} never traded in its window"
    return df, make, calls, fills, entries


def cut_points(df, calls, entries):
    """Around the first entry, and the first two bars that decided anything that day."""
    cuts = set()
    p = df.index.get_loc(entries[0])
    cuts.update(df.index[p - 2: p + 2])
    decided = pd.Series([ts for ts, o in calls.items() if o])
    day = decided.iloc[0].date()
    cuts.update(decided[decided.dt.date == day].head(2))
    return sorted(cuts)


def test_decisions_and_fills_on_truncated_data_equal_those_on_the_full_window(window):
    df, make, calls, fills, entries = window
    for t in cut_points(df, calls, entries):
        assert through(t, *run(df.loc[:t], make)) == through(t, calls, fills), f"truncated at {t}"


def test_scrambling_every_bar_after_t_changes_nothing_at_or_before_t(window):
    df, make, calls, fills, entries = window
    rng = np.random.default_rng(43)
    for t in cut_points(df, calls, entries)[::2]:
        p = df.index.get_loc(t)
        garbage = df.copy()
        factor = 1 + rng.uniform(-0.04, 0.04, len(df) - p - 1)
        for column in ("open", "high", "low", "close"):
            garbage.iloc[p + 1:, garbage.columns.get_loc(column)] = df[column].iloc[p + 1:].to_numpy() * factor
        garbage["volume"] = np.concatenate([df["volume"].iloc[: p + 1].to_numpy(),
                                            rng.integers(1, 1000, len(df) - p - 1)])
        assert through(t, *run(garbage, make)) == through(t, calls, fills), f"scrambled after {t}"


@pytest.mark.parametrize("name", sorted(STRATEGIES))
def test_each_strategy_trades_both_sides_and_leaves_by_stop_and_by_target_on_the_synthetic_market(mnq, name):
    trades = registry.get(name).trades(mnq, "MNQ", 1)
    assert len(trades) >= 5
    assert {t.side for t in trades} == {Side.LONG, Side.SHORT}
    assert {t.exit_type for t in trades} >= {FillType.STOP_LOSS, FillType.TAKE_PROFIT}
    assert len({t.entry_ts.tz_convert("America/New_York").date() for t in trades}) == len(trades)   # one a day
    for t in trades:
        local = t.entry_ts.tz_convert("America/New_York")
        assert t.sl_price is not None
        assert local.hour * 60 + local.minute <= 15 * 60                              # no entry after the window


def test_the_screen_strategies_have_stable_hashes_that_ignore_the_instrument():
    for name in ("a3", "a4", "a5"):
        strategy = registry.get(name)
        assert strategy.params_hash() == registry.get(name).params_hash() and len(strategy.params_hash()) == 12
        assert "symbol" not in strategy.params() and strategy.params()["flat_by"] == "15:55"
    assert len({registry.get(n).params_hash() for n in ("a1", "a2", "a3", "a4", "a5")}) == 5

