from __future__ import annotations

import pandas as pd
import pytest

from propbt.config import ContractSpec
from propbt.engine.broker import Broker
from propbt.engine.events import Bar, FillType, Order, OrderType, Side


@pytest.fixture
def mes_spec():
    return ContractSpec(symbol="MES", point_value=5.0, tick_size=0.25, tick_value=1.25, is_micro=True)


def make_bar(ts, o, h, l, c, symbol="MES", volume=100):
    return Bar(symbol=symbol, ts=pd.Timestamp(ts, tz="UTC"), open=o, high=h, low=l, close=c, volume=volume)


def test_market_order_fills_at_next_bar_open_not_current_close(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=0, commissions={"MES": 0.0}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5005, 4995, 5002)
    bar1 = make_bar("2025-01-06 14:31", 5010, 5015, 5008, 5012)

    order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET, contracts=1)
    broker.submit_order(order)

    fills0 = broker.process_bar(bar0)  # decided ON bar0 -- must not fill during bar0
    assert fills0 == []
    assert "MES" not in broker.open_positions

    fills1 = broker.process_bar(bar1)  # fills on the NEXT bar, at its open
    assert len(fills1) == 1
    assert fills1[0].price == bar1.open
    assert fills1[0].price != bar0.close
    assert fills1[0].ts == bar1.ts
    assert fills1[0].order_ts == bar0.ts


def test_market_order_slippage_is_adverse(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=2, commissions={"MES": 0.0}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5005, 4995, 5002)
    bar1 = make_bar("2025-01-06 14:31", 5010, 5015, 5008, 5012)

    long_order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET, contracts=1)
    broker.submit_order(long_order)
    broker.process_bar(bar0)
    fills = broker.process_bar(bar1)
    # buying: adverse slippage = higher price
    assert fills[0].price == pytest.approx(bar1.open + 2 * mes_spec.tick_size)


def test_stop_loss_hit_with_slippage_and_commission(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=1, commissions={"MES": 1.30}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5000, 5000, 5000)
    bar1 = make_bar("2025-01-06 14:31", 5000, 5001, 4998, 5000)  # entry bar
    bar2 = make_bar("2025-01-06 14:32", 4990, 4991, 4980, 4985)  # low breaches SL

    order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET,
                  contracts=2, sl_points=10, tp_points=50)
    broker.submit_order(order)
    broker.process_bar(bar0)
    entry_fills = broker.process_bar(bar1)
    assert entry_fills[0].fill_type is FillType.ENTRY
    entry_price = entry_fills[0].price
    sl_price = entry_price - 10  # long SL is below entry

    exit_fills = broker.process_bar(bar2)
    assert len(exit_fills) == 1
    exit_fill = exit_fills[0]
    assert exit_fill.fill_type is FillType.STOP_LOSS
    # sell to close -> adverse slippage is LOWER price
    assert exit_fill.price == pytest.approx(sl_price - 1 * mes_spec.tick_size)
    assert exit_fill.commission == pytest.approx(1.30 * 2)
    expected_pnl = (exit_fill.price - entry_price) * mes_spec.point_value * 2
    assert exit_fill.realized_pnl == pytest.approx(expected_pnl)
    assert "MES" not in broker.open_positions


def test_take_profit_hit_no_slippage(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=3, commissions={"MES": 0.0}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5000, 5000, 5000)
    bar1 = make_bar("2025-01-06 14:31", 5000, 5001, 4999, 5000)  # entry bar
    bar2 = make_bar("2025-01-06 14:32", 5015, 5025, 5010, 5020)  # high breaches TP

    order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET,
                  contracts=1, sl_points=50, tp_points=20)
    broker.submit_order(order)
    broker.process_bar(bar0)
    entry_fills = broker.process_bar(bar1)
    entry_price = entry_fills[0].price
    tp_price = entry_price + 20

    exit_fills = broker.process_bar(bar2)
    assert exit_fills[0].fill_type is FillType.TAKE_PROFIT
    assert exit_fills[0].price == pytest.approx(tp_price)  # exact, no slippage on limit-style TP fill


def test_same_bar_sl_hit_right_after_entry(mes_spec):
    # entry fills at this bar's open, and the SAME bar's range already
    # breaches the stop -- must close within the same bar, not one bar late.
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=0, commissions={"MES": 0.0}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5000, 5000, 5000)
    bar1 = make_bar("2025-01-06 14:31", 5000, 5002, 4985, 4990)  # open 5000, but low 4985 breaches a 10pt SL

    order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET,
                  contracts=1, sl_points=10, tp_points=100)
    broker.submit_order(order)
    broker.process_bar(bar0)
    fills = broker.process_bar(bar1)

    assert len(fills) == 2
    assert fills[0].fill_type is FillType.ENTRY
    assert fills[1].fill_type is FillType.STOP_LOSS
    assert "MES" not in broker.open_positions


def test_position_limit_rejects_oversized_entry(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=0, commissions={"MES": 0.0}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5000, 5000, 5000)
    bar1 = make_bar("2025-01-06 14:31", 5000, 5000, 5000, 5000)

    order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET, contracts=6)
    broker.submit_order(order)
    broker.process_bar(bar0)
    fills = broker.process_bar(bar1)

    assert fills == []
    assert "MES" not in broker.open_positions
    assert len(broker.rejections) == 1
    assert broker.rejections[0].reason == "position_limit"


def test_second_entry_while_position_open_is_rejected(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=0, commissions={"MES": 0.0}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5000, 5000, 5000)
    bar1 = make_bar("2025-01-06 14:31", 5000, 5000, 5000, 5000)
    bar2 = make_bar("2025-01-06 14:32", 5000, 5000, 5000, 5000)

    order1 = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET, contracts=1)
    broker.submit_order(order1)
    broker.process_bar(bar0)
    broker.process_bar(bar1)  # opens position
    assert "MES" in broker.open_positions

    order2 = Order(ts=bar1.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET, contracts=1)
    broker.submit_order(order2)
    fills = broker.process_bar(bar2)

    assert fills == []
    assert broker.rejections[-1].reason == "position_already_open"


def test_flatten_closes_position_and_cancels_pending(mes_spec):
    broker = Broker(contracts={"MES": mes_spec}, slippage_ticks=1, commissions={"MES": 1.30}, max_open_contracts=5)
    bar0 = make_bar("2025-01-06 14:30", 5000, 5000, 5000, 5000)
    bar1 = make_bar("2025-01-06 14:31", 5000, 5010, 4990, 5005)

    order = Order(ts=bar0.ts, symbol="MES", side=Side.LONG, order_type=OrderType.MARKET,
                  contracts=1, sl_points=100, tp_points=100)  # far away, won't trigger
    broker.submit_order(order)
    broker.process_bar(bar0)
    broker.process_bar(bar1)
    assert "MES" in broker.open_positions

    # a pending order that hasn't filled yet either
    late_order = Order(ts=bar1.ts, symbol="MES", side=Side.SHORT, order_type=OrderType.MARKET, contracts=1)
    broker.submit_order(late_order)

    flatten_fills = broker.flatten(bar1, FillType.MLL_BREACH_FLATTEN)
    assert len(flatten_fills) == 1
    assert flatten_fills[0].fill_type is FillType.MLL_BREACH_FLATTEN
    assert "MES" not in broker.open_positions
    assert broker._pending == []  # cancelled, not carried into the next bar


# ---- stop entries (A1 opening-range breakout) -------------------------------------------------------------

DECIDED = "2025-01-06 14:44"
NEXT = "2025-01-06 14:45"


def stop_broker(spec, slippage_ticks=1):
    return Broker(contracts={"MES": spec}, slippage_ticks=slippage_ticks, commissions={"MES": 0.0}, max_open_contracts=5)


def stop_order(side, trigger, **kw):
    return Order(ts=pd.Timestamp(DECIDED, tz="UTC"), symbol="MES", side=side, order_type=OrderType.STOP,
                 contracts=1, limit_price=trigger, **kw)


def bracket(group="g", **kw):
    """Buy stop at 5010 and sell stop at 4990, each stopped at the other and aiming one more range beyond."""
    return (stop_order(Side.LONG, 5010, sl_price=4990, tp_price=5050, oco_group=group, **kw),
            stop_order(Side.SHORT, 4990, sl_price=5010, tp_price=4950, oco_group=group, **kw))


def run_orders(broker, orders, *bar):
    for o in orders:
        broker.submit_order(o)
    return broker.process_bar(make_bar(NEXT, *bar))


@pytest.mark.parametrize("side,trigger,bar,price", [
    (Side.LONG, 5010, (5000, 5012, 4999, 5011), 5010.25),   # trigger + 1 tick, not the bar's high
    (Side.SHORT, 4990, (5000, 5001, 4988, 4989), 4989.75),
    (Side.LONG, 5010, (5000, 5010, 4999, 5005), 5010.25),   # a touch is enough
])
def test_stop_entry_fills_inside_the_bar_at_the_trigger(mes_spec, side, trigger, bar, price):
    fills = run_orders(stop_broker(mes_spec), [stop_order(side, trigger)], *bar)
    assert [(f.fill_type, f.price) for f in fills] == [(FillType.ENTRY, price)]


@pytest.mark.parametrize("side,trigger,bar,price", [
    (Side.LONG, 5010, (5016, 5018, 5014, 5017), 5016.25),
    (Side.SHORT, 4990, (4981, 4983, 4979, 4980), 4980.75),
])
def test_stop_entry_gapped_through_fills_at_the_open_not_the_trigger(mes_spec, side, trigger, bar, price):
    fills = run_orders(stop_broker(mes_spec), [stop_order(side, trigger)], *bar)
    assert fills[0].price == price


def test_untouched_stop_entry_is_gone_after_one_bar(mes_spec):
    broker = stop_broker(mes_spec)
    assert run_orders(broker, [stop_order(Side.LONG, 5010)], 5000, 5005, 4995, 5001) == []
    assert broker.pending_orders == [] and broker.rejections == []


def test_price_level_sl_and_tp_do_not_move_with_the_fill(mes_spec):
    broker = stop_broker(mes_spec)
    fills = run_orders(broker, [stop_order(Side.LONG, 5010, sl_price=4990, tp_price=5050)], 5016, 5018, 5014, 5017)
    assert (fills[0].price, fills[0].sl_price, fills[0].tp_price) == (5016.25, 4990, 5050)
    assert (broker.open_positions["MES"].sl_price, broker.open_positions["MES"].tp_price) == (4990, 5050)


def test_oco_cancels_the_other_side(mes_spec):
    broker = stop_broker(mes_spec)
    fills = run_orders(broker, bracket(), 5000, 5012, 4998, 5011)
    assert [(f.fill_type, f.side) for f in fills] == [(FillType.ENTRY, Side.LONG)]
    assert broker.pending_orders == [] and broker.rejections == []   # cancelled, not "position_already_open"


@pytest.mark.parametrize("bar,side,entry,stop", [
    ((5008, 5012, 4988, 5000), Side.LONG, 5010.25, 4989.75),    # opened near the top: the long side first
    ((4992, 5012, 4988, 5000), Side.SHORT, 4989.75, 5010.25),   # opened near the bottom: the short side first
    ((5000, 5012, 4988, 5000), Side.LONG, 5010.25, 4989.75),    # exactly between: submission order
])
def test_one_bar_over_both_sides_is_one_stopped_trade_not_two(mes_spec, bar, side, entry, stop):
    broker = stop_broker(mes_spec)
    fills = run_orders(broker, bracket(), *bar)
    assert [(f.fill_type, f.side, f.price) for f in fills] == [
        (FillType.ENTRY, side, entry), (FillType.STOP_LOSS, side, stop),
    ]
    assert fills[1].realized_pnl == -20.5 * mes_spec.point_value   # the range plus a tick each way
    assert broker.open_positions == {} and broker.pending_orders == []


def test_stop_entry_bar_that_reaches_the_target_takes_profit(mes_spec):
    fills = run_orders(stop_broker(mes_spec), bracket(), 5000, 5052, 4998, 5051)
    assert [(f.fill_type, f.price) for f in fills] == [(FillType.ENTRY, 5010.25), (FillType.TAKE_PROFIT, 5050)]


def test_order_never_fills_on_a_bar_at_or_after_its_expiry(mes_spec):
    for expire, n_fills in ((NEXT, 0), ("2025-01-06 14:46", 1)):
        broker = stop_broker(mes_spec)
        order = stop_order(Side.LONG, 5010, expire_ts=pd.Timestamp(expire, tz="UTC"))
        assert len(run_orders(broker, [order], 5000, 5012, 4999, 5011)) == n_fills
        assert broker.pending_orders == []


@pytest.mark.parametrize("kwargs", [
    {"sl_price": 4990, "sl_points": 5}, {"tp_price": 5050, "tp_points": 5},
    {"sl_price": 5010}, {"tp_price": 5000},
])
def test_order_rejects_contradictory_or_wrong_side_levels(kwargs):
    with pytest.raises(ValueError):
        stop_order(Side.LONG, 5010, **kwargs)
