"""The account overlay (propbt/engine/overlay.py, FXR_V2_SPEC.md section 8 G10c): the engine's
tracker and position cap judging this book PLUS another one, with no change at all when there is
no other book."""
from __future__ import annotations

import dataclasses
import datetime as dt

import pandas as pd
import pytest

from propbt.config import load_contracts, load_data_paths, load_execution, load_prop_rules, load_sessions
from propbt.data.loader import load_ohlcv
from propbt.engine.backtester import run_backtest
from propbt.engine.convention import V2
from propbt.engine.events import FillType, Order, OrderType, Side
from propbt.engine.overlay import OverlayView
from propbt.engine.stepper import EngineStepper
from propbt.strategy.placeholder import RandomStrategy
from tests.conftest import make_ohlcv


@pytest.fixture(scope="module")
def mes_week() -> pd.DataFrame:
    paths = load_data_paths()
    if "MES" not in paths or not paths["MES"].exists():
        pytest.skip("MES data file not present")
    return load_ohlcv("MES").loc["2024-02-05":"2024-02-09"].iloc[:3000]


def strat():
    return RandomStrategy(contracts=3, sl_points=6.0, tp_points=12.0, trade_prob=0.06, seed=5)


class Fixed:
    """An overlay with a view that is a function of the bar's timestamp."""

    def __init__(self, fn):
        self.fn = fn

    def view(self, ts):
        return self.fn(ts)


def stepper(df, overlay=None, strategy=None, prop=None, tracker=None, **kw):
    s = EngineStepper(
        symbol="MES", contracts=load_contracts(), prop_rules_config=prop or load_prop_rules(),
        sessions_config=load_sessions(), slippage_ticks=load_execution().slippage_ticks, strategy=strategy,
        overlay=overlay, prop_rules=tracker, **kw,
    )
    s.append(df)
    s.run()
    return s


@pytest.mark.needs_data
def test_an_all_zero_view_changes_nothing(mes_week):
    ref = run_backtest(
        mes_week, symbol="MES", strategy=strat(), contracts=load_contracts(), prop_rules_config=load_prop_rules(),
        sessions_config=load_sessions(), slippage_ticks=load_execution().slippage_ticks,
    )
    s = stepper(mes_week, overlay=Fixed(lambda ts: OverlayView()), strategy=strat())
    assert s.portfolio.fills == ref.fills
    assert s.rejections == ref.rejections
    assert s.equity_log == ref.equity_log
    assert s.finalize() == ref.combine
    # the observations are the same ones the bar loop gave the tracker, nothing added
    assert len(s.account_log) == len(ref.equity_log) and all(r[4] for r in s.account_log)


def _flat_df(n=120):
    idx = pd.date_range("2025-01-06 15:00:00", periods=n, freq="1min", tz="UTC")     # 10:00 ET, Monday
    opens = [5000.0] * n
    return make_ohlcv(idx, opens, [o + 1 for o in opens], [o - 1 for o in opens], opens, [10] * n)


class Every10:
    """Enters every tenth bar when flat; `tp` decides whether the position lingers (large) or
    is out again at once (0.5 point on bars that range one point)."""

    def __init__(self, tp):
        self.tp, self.calls = tp, []

    def on_bar(self, state):
        self.calls.append(state.bar.ts)
        if state.i % 10 == 0 and not state.open_positions:
            return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, order_type=OrderType.MARKET,
                          contracts=1, sl_points=500.0, tp_points=self.tp)]
        return []


def test_a_loss_in_the_other_book_locks_this_one_for_the_day_and_flattens_it():
    df = _flat_df()
    lock_at = df.index[30]
    # the other book realizes -$1,100 from bar 30 on (a manual loss): over the $1,000 daily limit
    overlay = Fixed(lambda ts: OverlayView(realized=-1100.0) if ts >= lock_at else OverlayView())
    strategy = Every10(tp=500.0)                      # the first position stays open until the lock
    s = stepper(df, overlay, strategy)
    flat = [f for f in s.portfolio.fills if f.fill_type is FillType.DAILY_LOCK_FLATTEN]
    assert len(flat) == 1 and flat[0].ts == lock_at
    assert next(r for r in s.equity_log if r.daily_locked).ts == lock_at
    # a locked day decides nothing more: the strategy is not even called after the lock bar
    assert max(strategy.calls) < lock_at


def test_without_the_other_book_the_same_strategy_keeps_trading_that_day():
    df = _flat_df()
    lock_at = df.index[30]
    quick = lambda: Every10(tp=0.5)
    overlay = Fixed(lambda ts: OverlayView(realized=-1100.0) if ts >= lock_at else OverlayView())
    locked = stepper(df, overlay, quick())
    free = stepper(df, None, quick())
    assert [f for f in locked.portfolio.fills if f.fill_type is FillType.ENTRY and f.ts > lock_at] == []
    assert any(f.fill_type is FillType.ENTRY and f.ts > lock_at for f in free.portfolio.fills)


def test_the_other_books_float_can_breach_the_floor_and_ends_the_run():
    idx = pd.date_range("2025-01-06 15:00:00", periods=60, freq="1min", tz="UTC")
    opens = [5000.0] * len(idx)
    df = make_ohlcv(idx, opens, [o + 1 for o in opens], [o - 1 for o in opens], opens, [10] * len(idx))
    breach = idx[20]
    overlay = Fixed(lambda ts: OverlayView(open_pnl=-2100.0, contracts=1) if ts >= breach else OverlayView())
    s = stepper(df, overlay, None)
    assert s.finished == "failed"
    assert s.equity_log[-1].ts == breach and s.equity_log[-1].breached
    assert s.finalize().fail_reason == "mll_breach"


def test_the_other_books_contracts_count_against_the_position_cap():
    idx = pd.date_range("2025-01-06 15:00:00", periods=10, freq="1min", tz="UTC")
    opens = [5000.0 + i for i in range(10)]
    df = make_ohlcv(idx, opens, [o + 1 for o in opens], [o - 1 for o in opens], opens, [10] * 10)

    class One:
        def on_bar(self, state):
            if state.i != 0:
                return []
            return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, order_type=OrderType.MARKET, contracts=2)]

    # Convention 2 counts contracts: the view's 4 + this book's 2 > the cap of 5.
    held = stepper(df, Fixed(lambda ts: OverlayView(contracts=4)), One(), convention=V2)
    assert [r.reason for r in held.rejections] == ["position_limit"]
    assert [f for f in held.portfolio.fills if f.fill_type is FillType.ENTRY] == []
    room = stepper(df, Fixed(lambda ts: OverlayView(contracts=3)), One(), convention=V2)       # 3 + 2 = 5
    assert room.rejections == []
    assert len([f for f in room.portfolio.fills if f.fill_type is FillType.ENTRY]) == 1


def test_the_other_books_cap_weight_counts_in_mini_equivalents_under_convention_3():
    idx = pd.date_range("2025-01-06 15:00:00", periods=10, freq="1min", tz="UTC")
    opens = [5000.0 + i for i in range(10)]
    df = make_ohlcv(idx, opens, [o + 1 for o in opens], [o - 1 for o in opens], opens, [10] * 10)

    class One:
        def on_bar(self, state):
            if state.i != 0:
                return []
            return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, order_type=OrderType.MARKET, contracts=2)]

    # 2 MES = 0.2 of the 5.0 cap; the view carries its weight in the same unit (49 micros = 4.9).
    held = stepper(df, Fixed(lambda ts: OverlayView(contracts=4.9)), One())          # 4.9 + 0.2 > 5.0
    assert [r.reason for r in held.rejections] == ["position_limit"]
    room = stepper(df, Fixed(lambda ts: OverlayView(contracts=4.8)), One())          # 4.8 + 0.2 = 5.0
    assert room.rejections == []


def test_an_exit_stamped_on_a_days_last_bar_is_credited_to_that_day():
    """Rule A1 shows an exit one bar late, which is the next trading day's first bar when the
    exit is on the last bar of a day; the tracker is told about the old day first."""
    day1_end = pd.Timestamp("2025-01-06 21:59:00", tz="UTC")                   # 16:59 ET, the last bar of day 1
    first = pd.Timestamp("2025-01-06 23:00:00", tz="UTC")                      # 18:00 ET: day 2
    idx = list(pd.date_range(day1_end - pd.Timedelta(minutes=4), day1_end, freq="1min")) + \
        list(pd.date_range(first, periods=5, freq="1min"))
    opens = [5000.0] * len(idx)
    df = make_ohlcv(idx, opens, [o + 1 for o in opens], [o - 1 for o in opens], opens, [10] * len(idx))
    # a manual exit stamped on day 1's last bar realizes -$300; the engine sees it from the next bar
    overlay = Fixed(lambda ts: OverlayView(realized=-300.0) if ts > day1_end else OverlayView())
    s = stepper(df, overlay, None)
    verdict = s.finalize()
    by_day = {d.trading_day: d for d in verdict.day_logs}
    d1, d2 = dt.date(2025, 1, 6), dt.date(2025, 1, 7)
    assert by_day[d1].daily_pnl == -300.0          # day 1 owns it
    assert by_day[d2].daily_pnl == 0.0
    # the catch-up observation is in the log, stamped with day 1 at day 2's first bar
    assert any(ts == first and day == d1 and not bar_row for ts, day, _, _, bar_row, *_ in s.account_log)
