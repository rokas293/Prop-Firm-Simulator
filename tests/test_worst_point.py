"""R1 engine convention v2: the account is judged at each bar's worst point, and a forced
flatten fills at the worse of the bar's close and the threshold-crossing price.

Hand-built bars on MNQ ($2 / point), 5 contracts = $10 per point, zero slippage so the
numbers are exact. Floor / daily limit are chosen so each case is a few points wide.
"""
from __future__ import annotations

import pandas as pd
import pytest

from propbt.config import PropRulesConfig, load_contracts, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.convention import V1, V2, EngineConvention
from propbt.engine.events import FillType, Order, OrderType, Side
from tests.conftest import make_ohlcv

T0 = pd.Timestamp("2025-01-06 10:00", tz="America/New_York").tz_convert("UTC")


def cfg(**kw) -> PropRulesConfig:
    base = dict(
        start_balance=50000.0, profit_target=100000.0, mll_initial_offset=200.0,   # floor 49,800 = -20 pts @5
        mll_freeze_trigger_balance=None, mll_freeze_floor=None, daily_loss_limit=None,
        consistency_max_pct=None, max_open_contracts=5, commissions={"MNQ": 0.0}, mll_type="static",
    )
    base.update(kw)
    return PropRulesConfig(**base)


class Entry:
    """Market order on the bar at index `at`; one position, fixed size and SL/TP in points."""

    def __init__(self, at=0, side=Side.LONG, contracts=5, sl=None, tp=None):
        self.at, self.side, self.contracts, self.sl, self.tp = at, side, contracts, sl, tp

    def on_bar(self, state):
        if state.bar.ts != T0 + pd.Timedelta(minutes=self.at):
            return []
        return [Order(ts=state.bar.ts, symbol=state.symbol, side=self.side, order_type=OrderType.MARKET,
                      contracts=self.contracts, sl_points=self.sl, tp_points=self.tp)]


def frame(ohlc):
    """ohlc: list of (open, high, low, close), one per minute from T0."""
    idx = pd.date_range(T0, periods=len(ohlc), freq="1min")
    o, h, l, c = zip(*ohlc)
    return make_ohlcv(idx, list(o), list(h), list(l), list(c), [10] * len(idx))


def run(df, strategy, config, convention):
    return run_backtest(
        df, symbol="MNQ", strategy=strategy, contracts=load_contracts(), prop_rules_config=config,
        sessions_config=load_sessions(), slippage_ticks=0, convention=convention,
    )


# bar 0 decides, bar 1 fills at its open (20,000); then the path under test.
def path(*bars):
    return frame([(20000, 20001, 19999, 20000), (20000, 20001, 19999, 20000), *bars])


def kinds(r):
    return [(f.fill_type, f.ts, f.price) for f in r.fills]


# ---------------------------------------------------------------------------

def test_v1_is_the_default_and_a_quiet_path_is_identical_in_both_conventions():
    df = path((20000, 20002, 19998, 20001), (20001, 20003, 19999, 20002), (20002, 20002, 20002, 20002))
    a = run(df, Entry(sl=50, tp=50), cfg(), V1)
    b = run(df, Entry(sl=50, tp=50), cfg(), V2)
    assert kinds(a) == kinds(b)
    assert [(r.ts, r.balance, r.equity) for r in a.equity_log] == [(r.ts, r.balance, r.equity) for r in b.equity_log]
    assert a.combine == b.combine


def test_a_dip_through_the_max_loss_floor_that_closes_back_above_it_fails_v2_only():
    # bar 2: low 19,970 = -30 pts = -$300 (floor is -$200) but it closes 19,990 = -$100
    df = path((20000, 20000, 19970, 19990), (19990, 19995, 19985, 19990))
    v1 = run(df, Entry(), cfg(), V1)
    assert v1.combine.status == "incomplete"
    v2 = run(df, Entry(), cfg(), V2)
    assert v2.combine.status == "failed" and v2.combine.fail_reason == "mll_breach"
    assert v2.combine.fail_ts == T0 + pd.Timedelta(minutes=2)
    row = v2.equity_log[-1]
    assert row.equity == 20000 * 0 + 50000.0 - 100.0       # close mark kept for display
    assert row.equity_low == 50000.0 - 300.0               # the bar's worst point


def test_forced_flatten_fills_at_the_crossing_price_when_the_bar_closed_better():
    df = path((20000, 20000, 19970, 19990))
    r = run(df, Entry(), cfg(), V2)
    flat = [f for f in r.fills if f.fill_type is FillType.MLL_BREACH_FLATTEN]
    assert len(flat) == 1
    assert flat[0].price == 19980.0                        # floor 49,800 -> -$200 -> 20 pts below 20,000
    assert flat[0].realized_pnl == -200.0


def test_forced_flatten_fills_at_the_close_when_the_bar_closed_worse_than_the_crossing():
    df = path((20000, 20000, 19960, 19965))
    r = run(df, Entry(), cfg(), V2)
    flat = [f for f in r.fills if f.fill_type is FillType.MLL_BREACH_FLATTEN][0]
    assert flat.price == 19965.0                           # worse of close (19,965) and crossing (19,980)


def test_a_gap_open_beyond_the_level_crosses_at_the_open_not_at_the_level():
    # open 19,950 is already past the 19,980 crossing: a real liquidation cannot be better than the open
    df = path((19950, 19990, 19950, 19985))
    r = run(df, Entry(), cfg(), V2)
    flat = [f for f in r.fills if f.fill_type is FillType.MLL_BREACH_FLATTEN][0]
    assert flat.price == 19950.0


def test_short_is_mirrored_and_the_worse_price_is_the_higher_one():
    df = path((20000, 20030, 20000, 20010))
    r = run(df, Entry(side=Side.SHORT), cfg(), V2)
    assert r.combine.fail_reason == "mll_breach"
    flat = [f for f in r.fills if f.fill_type is FillType.MLL_BREACH_FLATTEN][0]
    assert flat.price == 20020.0                           # crossing +20 pts (close 20,010 is the better one)


def test_daily_lock_is_seen_at_the_extreme_and_flattens_and_blocks_the_strategy():
    c = cfg(mll_initial_offset=2000.0, daily_loss_limit=150.0)       # lock at -15 pts @5
    df = path((20000, 20000, 19980, 19995), (19995, 19996, 19994, 19995), (19995, 19996, 19994, 19995))

    class Twice(Entry):
        def on_bar(self, state):
            if state.bar.ts in (T0, T0 + pd.Timedelta(minutes=3)):
                return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, order_type=OrderType.MARKET,
                              contracts=5, sl_points=None, tp_points=None)]
            return []

    v1 = run(df, Twice(), c, V1)
    assert not any(f.fill_type is FillType.DAILY_LOCK_FLATTEN for f in v1.fills)
    v2 = run(df, Twice(), c, V2)
    flat = [f for f in v2.fills if f.fill_type is FillType.DAILY_LOCK_FLATTEN]
    assert len(flat) == 1 and flat[0].ts == T0 + pd.Timedelta(minutes=2)
    assert flat[0].price == 19985.0                        # -15 pts crossing (close 19,995 was better)
    assert v2.equity_log[2].daily_locked
    # the second entry decided on a locked day is never decided: strategy not called
    assert [f for f in v2.fills if f.fill_type is FillType.ENTRY] == [v2.fills[0]]


def test_a_stop_loss_exit_is_its_own_worst_point():
    # SL 10 pts; the bar gaps through it to 19,950 but the stop fills at 19,990 (-$100, above the floor)
    df = path((20000, 20000, 19950, 19955))
    r = run(df, Entry(sl=10), cfg(), V2)
    stop = [f for f in r.fills if f.fill_type is FillType.STOP_LOSS][0]
    assert stop.price == 19990.0
    assert r.combine.status == "incomplete"                # the low (-$500) is NOT the account's worst point
    assert r.equity_log[-1].equity_low == 50000.0 - 100.0


def test_a_take_profit_exit_still_carries_the_dip_that_came_before_it():
    # SL 30 / TP 10: the bar dips 25 pts (-$250, past the -$200 floor, not the stop) and also tags the TP.
    df = path((20000, 20012, 19975, 20011))
    v1 = run(df, Entry(sl=30, tp=10), cfg(), V1)
    assert v1.combine.status == "incomplete"
    v2 = run(df, Entry(sl=30, tp=10), cfg(), V2)
    assert v2.combine.status == "failed"                   # bound, not path: documented pessimism
    assert v2.equity_log[-1].equity_low == 50000.0 - 250.0


def test_an_entry_in_the_bar_is_exposed_to_that_bars_extreme():
    df = frame([(20000, 20001, 19999, 20000), (20000, 20000, 19970, 19990)])   # fills bar 1 at 20,000
    r = run(df, Entry(), cfg(), V2)
    assert r.combine.fail_reason == "mll_breach" and r.combine.fail_ts == T0 + pd.Timedelta(minutes=1)


def test_no_look_ahead_a_bar_is_judged_from_its_own_ohlc_only():
    base = path((20000, 20001, 19995, 20000), (20000, 20001, 19995, 20000))
    poisoned = path((20000, 20001, 19995, 20000), (20000, 20001, 19500, 19500))   # changes bar 3 only
    a = run(base, Entry(), cfg(), V2)
    b = run(poisoned, Entry(), cfg(), V2)
    assert [(r.ts, r.balance, r.equity, r.equity_low) for r in a.equity_log[:3]] == \
           [(r.ts, r.balance, r.equity, r.equity_low) for r in b.equity_log[:3]]
    assert a.combine.status == "incomplete" and b.combine.status == "failed"


def test_intraday_trailing_floor_sees_the_favourable_extreme_first():
    c = cfg(mll_type="intraday_trailing", mll_initial_offset=200.0)
    # +30 pts high lifts the floor to 50,100; the low (-10 pts from entry = -$100 -> 49,900) is then below it
    df = path((20000, 20030, 19990, 20000))
    v1 = run(df, Entry(), c, V1)
    assert v1.combine.status == "incomplete"               # close-marked: equity 50,000, floor 49,800
    v2 = run(df, Entry(), c, V2)
    assert v2.combine.status == "failed"                   # floor 50,100 (high first), low 49,900 <= floor


@pytest.mark.parametrize("conv", [V1, EngineConvention(flatten_worse_of=True)])
def test_flatten_price_alone_changes_nothing_when_the_trigger_bar_closed_at_the_threshold_or_worse(conv):
    df = path((20000, 20000, 19960, 19965))
    r = run(df, Entry(), cfg(), conv)
    flat = [f for f in r.fills if f.fill_type is FillType.MLL_BREACH_FLATTEN][0]
    assert flat.price == 19965.0
