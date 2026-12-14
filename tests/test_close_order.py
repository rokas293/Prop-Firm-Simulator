"""The `close` order (OrderType.CLOSE): close the open position at market, at the close of the first eligible bar.
Additive: a run whose strategy never emits one is unchanged (the goldens hold that)."""
from __future__ import annotations

import dataclasses

import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Order, OrderType, Side
from tests.conftest import make_ohlcv

CONTRACTS, RULES, SESSIONS = load_contracts(), load_prop_rules(), load_sessions()
TICK = CONTRACTS["MNQ"].tick_size


def _bars(rows):
    idx = pd.date_range("2024-03-04 15:00", periods=len(rows), freq="1min", tz="UTC")
    o, h, low, c = ([r[i] for r in rows] for i in range(4))
    return make_ohlcv(idx, o, h, low, c, [10] * len(rows))


class Script:
    """{bar number: [(order type, side, contracts)]}"""

    def __init__(self, orders):
        self.orders = orders

    def on_bar(self, state):
        return [
            Order(ts=state.bar.ts, symbol="MNQ", side=side, order_type=kind, contracts=n)
            for kind, side, n in self.orders.get(state.i, [])
        ]


def _run(rows, orders, rules=RULES, **kwargs):
    return run_backtest(_bars(rows), "MNQ", Script(orders), CONTRACTS, rules, SESSIONS, **kwargs)


ROWS = [(100.0, 100.5, 99.5, 100.0), (101.0, 102.0, 100.0, 101.0), (101.0, 106.0, 101.0, 105.0),
        (105.0, 105.5, 104.5, 105.0)]
BUY, CLOSE = OrderType.MARKET, OrderType.CLOSE


def test_it_fills_at_the_next_bars_close_with_slippage_and_commission():
    result = _run(ROWS, {0: [(BUY, Side.LONG, 2)], 1: [(CLOSE, Side.LONG, 2)]})
    entry, exit_ = result.fills
    assert entry.price == 101.0 + TICK and entry.ts == _bars(ROWS).index[1]
    assert exit_.fill_type is FillType.MARKET_CLOSE and exit_.ts == _bars(ROWS).index[2]
    assert exit_.price == 105.0 - TICK and exit_.contracts == 2
    assert exit_.commission == RULES.commissions["MNQ"] * 2


def test_entry_and_close_decided_together_open_and_close_in_one_bar():
    result = _run(ROWS, {0: [(BUY, Side.LONG, 1), (CLOSE, Side.LONG, 1)]})
    entry, exit_ = result.fills
    assert entry.ts == exit_.ts and exit_.price == 101.0 - TICK


@pytest.mark.parametrize("orders", [
    {0: [(CLOSE, Side.LONG, 1)]},                                            # nothing open
    {0: [(BUY, Side.LONG, 1)], 1: [(CLOSE, Side.SHORT, 1)]},                 # not that side
])
def test_it_does_nothing_without_a_position_of_its_side(orders):
    result = _run(ROWS, orders)
    assert not any(f.fill_type is FillType.MARKET_CLOSE for f in result.fills) and not result.rejections


def test_the_stop_on_the_same_bar_comes_first():
    rows = [ROWS[0], ROWS[1], (101.0, 101.0, 80.0, 100.0)]

    class Stopped(Script):
        def on_bar(self, state):
            return [dataclasses.replace(o, sl_points=10.0) if o.order_type is BUY else o for o in super().on_bar(state)]

    result = run_backtest(_bars(rows), "MNQ", Stopped({0: [(BUY, Side.LONG, 1)], 1: [(CLOSE, Side.LONG, 1)]}),
                          CONTRACTS, RULES, SESSIONS)
    assert [f.fill_type for f in result.fills] == [FillType.ENTRY, FillType.STOP_LOSS]


def test_a_daily_limit_crossed_inside_the_exit_bar_comes_first():
    # the close order fills at the bar's close; the low of that bar had already crossed the limit
    rows = [ROWS[0], (100.0, 100.5, 99.5, 100.0), (100.0, 101.0, 49.0, 101.0), ROWS[0]]
    result = _run(rows, {0: [(BUY, Side.LONG, 10)], 1: [(CLOSE, Side.LONG, 10)]})
    assert [f.fill_type for f in result.fills] == [FillType.ENTRY, FillType.DAILY_LOCK_FLATTEN]
    assert result.equity_log[2].daily_locked and result.equity_log[2].equity_low <= RULES.start_balance - 1000


def test_an_excluded_day_refuses_an_entry_but_never_a_close():
    day = _run(ROWS, {}).equity_log[0].trading_day
    result = _run(ROWS, {0: [(BUY, Side.LONG, 1)], 1: [(CLOSE, Side.LONG, 1)]}, excluded_days={day})
    assert not result.fills and [r.reason for r in result.rejections] == ["excluded_day"]
