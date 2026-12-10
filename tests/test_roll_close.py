"""Data version 2 (#47): the engine carries nothing across a contract switch. A position is closed on the last
bar of the old contract (a "closed for roll" fill) and working orders are cancelled. No market data."""
from __future__ import annotations

import dataclasses
import datetime as dt

import pandas as pd

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data import rolls
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Order, OrderType, Side
from tests.conftest import make_ohlcv

SCHEDULE = rolls.schedule_from_calendar(
    [rolls.Segment("MESH5", dt.date(2025, 1, 2)), rolls.Segment("MESM5", dt.date(2025, 3, 18))])
OLD, NEW = 5000.0, 5040.0       # the two contracts trade at different prices
# Topstep itself is flat by 16:10, so only a rule set that allows holding overnight can reach a switch.
HOLDING_ALLOWED = dataclasses.replace(load_prop_rules(), no_overnight=False, no_weekend=False)


class _Once:
    """One order, decided on the first bar."""

    def __init__(self, **order):
        self.order = order

    def on_bar(self, state):
        if state.i:
            return []
        return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, contracts=1, **self.order)]


def _bars(old_end="2025-03-17 20:59", new_price=NEW):
    old = pd.date_range("2025-03-17 20:50", old_end, freq="1min", tz="UTC")
    new = pd.date_range("2025-03-17 22:00", periods=5, freq="1min", tz="UTC")
    prices = [OLD] * len(old) + [new_price] * len(new)
    return make_ohlcv(old.append(new), prices, [p + 1 for p in prices], [p - 1 for p in prices], prices,
                      [10] * len(prices))


def _run(df, strategy, schedule=SCHEDULE):
    return run_backtest(df, symbol="MES", strategy=strategy, contracts=load_contracts(),
                        prop_rules_config=HOLDING_ALLOWED, sessions_config=load_sessions(), slippage_ticks=0,
                        roll_schedule=schedule)


def _market():
    return _Once(order_type=OrderType.MARKET)


def test_a_position_is_closed_on_the_last_bar_before_the_switch():
    result = _run(_bars(), _market())
    assert [f.fill_type for f in result.fills] == [FillType.ENTRY, FillType.CLOSED_FOR_ROLL]
    closed = result.fills[-1]
    assert closed.ts == pd.Timestamp("2025-03-17 20:59", tz="UTC")
    assert closed.price == OLD                                  # never the new contract's price


def test_when_the_old_contract_stops_short_it_is_closed_at_its_last_bar():
    result = _run(_bars(old_end="2025-03-17 20:55"), _market())
    closed = result.fills[-1]
    assert closed.fill_type == FillType.CLOSED_FOR_ROLL
    assert (closed.ts, closed.price) == (pd.Timestamp("2025-03-17 20:55", tz="UTC"), OLD)


def test_a_working_order_does_not_survive_the_switch():
    # a buy limit under the old contract's price, which the new contract's bars would reach
    result = _run(_bars(new_price=4900.0), _Once(order_type=OrderType.LIMIT, limit_price=4950.0))
    assert result.fills == []


def test_without_a_schedule_nothing_changes():
    result = _run(_bars(), _market(), schedule=None)
    assert [f.fill_type for f in result.fills] == [FillType.ENTRY]
