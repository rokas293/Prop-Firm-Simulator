"""A1 on the synthetic market: no look-ahead (truncation and scramble), and its recorded results."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Side
from propbt.research.a1 import limits_off
from propbt.strategy.opening_range import (
    OpeningRangeBreakout,
    OpeningRangeConfig,
    a1_prop_rules,
)
from tests.engine_golden import dumps
from tests.synthetic.a1_golden_cases import CASES, FIXTURE_DIR, run_case

pytestmark = pytest.mark.synthetic

CONFIG = OpeningRangeConfig()


class Recording:
    def __init__(self, inner):
        self.inner, self.calls = inner, {}

    def on_bar(self, state):
        orders = self.inner.on_bar(state)
        self.calls[state.bar.ts] = tuple(orders)
        return orders


class LeakyRange(OpeningRangeBreakout):
    """Planted look-ahead: submits only the sides the NEXT hour's bars will actually reach."""

    def __init__(self, frame):
        super().__init__(CONFIG, load_contracts()["MNQ"])
        self.frame = frame

    def on_bar(self, state):
        orders = super().on_bar(state)
        ahead = self.frame.loc[state.bar.ts: state.bar.ts + pd.Timedelta(hours=1)]
        reached = {Side.LONG: lambda price: ahead["high"].max() >= price,
                   Side.SHORT: lambda price: ahead["low"].min() <= price}
        return [o for o in orders if reached[o.side](o.limit_price)]


def run(df, strategy=None):
    recording = Recording(strategy or OpeningRangeBreakout(CONFIG, load_contracts()["MNQ"]))
    result = run_backtest(
        df, symbol="MNQ", strategy=recording, contracts=load_contracts(),
        prop_rules_config=a1_prop_rules(limits_off(load_prop_rules()), CONFIG), sessions_config=load_sessions(),
        slippage_ticks=load_execution().slippage_ticks,
    )
    return recording.calls, result.fills


def through(t, calls, fills):
    return {ts: o for ts, o in calls.items() if ts <= t}, [f for f in fills if f.ts <= t]


@pytest.fixture(scope="module")
def week(mnq):
    df = mnq.loc["2023-03-13":"2023-03-17"]      # the week after the US spring DST change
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
    rng = np.random.default_rng(37)
    for t in cut_points(df, calls, entries)[::3]:
        p = df.index.get_loc(t)
        garbage = df.copy()
        factor = 1 + rng.uniform(-0.04, 0.04, len(df) - p - 1)
        for column in ("open", "high", "low", "close"):
            garbage.iloc[p + 1:, garbage.columns.get_loc(column)] = df[column].iloc[p + 1:].to_numpy() * factor
        assert through(t, *run(garbage)) == through(t, calls, fills), f"scrambled after {t}"


def test_the_truncation_check_catches_a_planted_leak(week):
    df, _, _, _ = week
    calls, fills = run(df, LeakyRange(df))
    with_orders = [ts for ts, o in calls.items() if o]
    assert any(
        through(t, *run(df.loc[:t], LeakyRange(df.loc[:t]))) != through(t, calls, fills) for t in with_orders[:200:5]
    )


@pytest.mark.parametrize("name", list(CASES))
def test_a1_reproduces_its_synthetic_reference(synthetic_env, name):
    path = FIXTURE_DIR / f"{name}.json"
    assert path.exists(), f"missing {path}: python -m tests.fixtures.record_synthetic_golden_a1"
    golden = json.loads(path.read_text(encoding="utf-8"))
    out = json.loads(dumps(run_case(name)))
    for key in golden:
        assert out[key] == golden[key], f"{name}: {key} differs from the reference"
    assert out.keys() == golden.keys()


def test_the_a1_references_cover_every_way_out_and_both_sides():
    trades = [t for name in CASES for t in json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))["trades"]]
    assert {t["exit_type"] for t in trades} >= {"stop_loss", "take_profit", "session_close_flatten"}
    assert {t["side"] for t in trades} == {"long", "short"}
    days = [(t["symbol"], t["entry_ts"][:10]) for t in trades if t["entry_ts"] < "2025"]
    assert len(set(days)) > 20
