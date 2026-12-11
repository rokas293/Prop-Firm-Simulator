"""Data-quality flags (#47): the committed file, and that research opens no position on an excluded day while the
bars stay as they are. No market data."""
from __future__ import annotations

import dataclasses
import datetime as dt

import pandas as pd

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data import quality
from propbt.engine.backtester import run_backtest
from propbt.engine.events import Order, OrderType, Side
from propbt.research.pass_lab.guard import OOS_FIRST_TRADING_DAY
from tests.conftest import make_ohlcv

D = dt.date
RULES = dataclasses.replace(load_prop_rules(), no_overnight=False, no_weekend=False)


class _At:
    """A market buy decided on each of the given bars."""

    def __init__(self, *times):
        self.times = {pd.Timestamp(t, tz="UTC") for t in times}

    def on_bar(self, state):
        if state.bar.ts not in self.times:
            return []
        return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, order_type=OrderType.MARKET, contracts=1,
                      sl_points=50.0, tp_points=50.0)]


def _bars():
    # the end of trading day 2025-03-11 (to 16:59 ET = 20:59 UTC) and the start of 2025-03-12 (from 22:00 UTC)
    idx = pd.date_range("2025-03-11 20:55", "2025-03-11 20:59", freq="1min", tz="UTC").append(
        pd.date_range("2025-03-11 22:00", periods=5, freq="1min", tz="UTC"))
    n = len(idx)
    return make_ohlcv(idx, [100.0] * n, [101.0] * n, [99.0] * n, [100.0] * n, [10] * n)


def _run(strategy, excluded):
    return run_backtest(_bars(), symbol="MES", strategy=strategy, contracts=load_contracts(), prop_rules_config=RULES,
                        sessions_config=load_sessions(), slippage_ticks=0, excluded_days=excluded)


def test_no_position_is_opened_on_an_excluded_day():
    result = _run(_At("2025-03-11 22:01"), frozenset({D(2025, 3, 12)}))
    assert result.fills == []
    assert [r.reason for r in result.rejections] == ["excluded_day"]


def test_an_order_decided_the_day_before_does_not_fill_on_it():
    result = _run(_At("2025-03-11 20:59"), frozenset({D(2025, 3, 12)}))
    assert result.fills == [] and [r.reason for r in result.rejections] == ["excluded_day"]


def test_the_bars_and_the_other_days_are_untouched():
    strategy = _At("2025-03-11 20:55", "2025-03-11 22:01")
    result = _run(strategy, frozenset({D(2025, 3, 12)}))
    assert [f.ts for f in result.fills] == [pd.Timestamp("2025-03-11 20:56", tz="UTC")]
    assert len(result.equity_log) == len(_bars())
    assert len(_run(_At("2025-03-11 22:01"), frozenset()).fills) == 1


def test_the_committed_flags():
    days = quality.load_data_days()
    assert days.excluded == {D(2025, 11, 28): 645}
    assert len(days.degraded) == 13 and D(2024, 9, 18) in days.degraded


def test_nothing_in_sample_is_excluded():
    """Pass Lab simulates from its own signal tables and does not read the flag. That is only right while no
    in-sample day is excluded: if one ever is, wire the flag into Pass Lab."""
    assert all(day >= OOS_FIRST_TRADING_DAY for day in quality.excluded_days())


def test_the_file_round_trips_and_a_missing_one_means_no_flags(tmp_path):
    days = quality.DataDays(degraded=frozenset({D(2025, 3, 11)}), excluded={D(2025, 3, 12): 90})
    path = tmp_path / "days.yaml"
    quality.write_data_days(days, path)
    assert quality.load_data_days(path) == days
    assert quality.load_data_days(tmp_path / "none.yaml") == quality.DataDays()
