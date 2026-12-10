"""Pins the gap rule for stops (docs/ARCHITECTURE.md, Conventions), through the whole engine: a strategy
submits an order on one bar's close and `run_backtest` fills it on the next.

A stop ENTRY the bar gaps through fills at that bar's open. A stop-LOSS gapped through still fills at the
stop price: a known optimism, pinned so it cannot change unnoticed (recorded results depend on it).
"""
from __future__ import annotations

import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Order, OrderType, Side


class OneStop:
    """One stop entry, decided on the first bar."""

    def __init__(self, side, trigger, stop_loss):
        self.side, self.trigger, self.stop_loss = side, trigger, stop_loss

    def on_bar(self, state):
        if state.i != 0:
            return []
        return [Order(ts=state.bar.ts, symbol=state.symbol, side=self.side, order_type=OrderType.STOP,
                      contracts=1, limit_price=self.trigger, sl_price=self.stop_loss)]


def fills(side, trigger, stop_loss, *bars):
    index = pd.date_range("2024-02-06 15:00", periods=len(bars) + 1, freq="1min", tz="UTC", name="ts_event")
    frame = pd.DataFrame([(20000, 20000, 20000, 20000), *bars], index=index,
                         columns=["open", "high", "low", "close"], dtype="float64")
    frame["volume"] = 100
    return run_backtest(
        frame, symbol="MNQ", strategy=OneStop(side, trigger, stop_loss), contracts=load_contracts(),
        prop_rules_config=load_prop_rules(), sessions_config=load_sessions(), slippage_ticks=1,
    ).fills


@pytest.mark.parametrize("side,trigger,stop_loss,open_,price", [
    (Side.LONG, 20010, 19990, 20025, 20025.25),    # gapped over the buy stop: the open, plus a tick
    (Side.SHORT, 19990, 20010, 19975, 19974.75),   # gapped under the sell stop
    (Side.LONG, 20010, 19990, 20010, 20010.25),    # opening ON the trigger is not a gap
    (Side.LONG, 20010, 19990, 20005, 20010.25),    # opening short of it: the trigger, reached inside the bar
])
def test_a_stop_entry_fills_at_the_worse_of_trigger_and_open(side, trigger, stop_loss, open_, price):
    top, bottom = max(open_, trigger) + 2, min(open_, trigger) - 2
    (entry,) = fills(side, trigger, stop_loss, (open_, top, bottom, open_))
    assert (entry.fill_type, entry.price) == (FillType.ENTRY, price)


def test_a_stop_loss_gapped_through_still_fills_at_the_stop():
    entry, exit_ = fills(
        Side.LONG, 20010, 19990,
        (20000, 20012, 19999, 20011),       # entered at 20010.25
        (19950, 19955, 19940, 19945),       # opens 40 points under the stop
    )
    assert (entry.price, exit_.fill_type, exit_.price) == (20010.25, FillType.STOP_LOSS, 19989.75)
