"""A1, the opening-range breakout, on hand-built bars through the real engine (no market data needed).

Every day below is flat at 20000 except the minutes named. The 09:31 bar sets the range 19990..20010
(20 points), so the long entry is 20010.25 (1 tick slippage), its stop 19990, its 2R target 20050.
"""
from __future__ import annotations

import dataclasses

import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules
from propbt.engine.events import FillType, Side
from propbt.research.a1 import limits_off, run_a1
from propbt.strategy.opening_range import (
    OpeningRangeBreakout,
    OpeningRangeConfig,
    a1_prop_rules,
    load_opening_range_config,
)

DAY = "2024-02-06"
RANGE = {"09:31": (20000, 20010, 19990, 20000)}
UP = (20000, 20012, 19999, 20011)       # reaches the high only
DOWN = (20000, 20001, 19988, 19989)     # reaches the low only


def day(date=DAY, bars=None, first="09:30", last="16:20", range_bars=RANGE):
    index = pd.date_range(f"{date} {first}", f"{date} {last}", freq="1min", tz="America/New_York")
    df = pd.DataFrame(20000.0, index=index, columns=["open", "high", "low", "close"])
    for hhmm, ohlc in {**range_bars, **(bars or {})}.items():
        t = pd.Timestamp(f"{date} {hhmm}", tz="America/New_York")
        if t in df.index:
            df.loc[t] = ohlc
    df["volume"] = 100
    df.index = df.index.tz_convert("UTC").rename("ts_event")
    return df


def trades(df, **config):
    return run_a1(df, OpeningRangeConfig(**config), limits_off(load_prop_rules())).trades


def et(ts):
    return ts.tz_convert("America/New_York").strftime("%H:%M")


def test_long_breakout_is_held_to_the_1555_flat():
    (t,) = trades(day(bars={"10:00": UP, "15:54": (20020, 20022, 20019, 20021)}))
    assert (t.side, t.contracts, et(t.entry_ts), t.entry_price) == (Side.LONG, 1, "10:00", 20010.25)
    assert (t.sl_price, t.tp_price) == (19990, 20050)
    assert (t.exit_type, et(t.exit_ts), t.exit_price) == (FillType.SESSION_CLOSE_FLATTEN, "15:54", 20020.75)
    assert t.realized_pnl == pytest.approx((20020.75 - 20010.25) * 2 - 1.30)
    assert t.risk_dollars == pytest.approx(20.25 * 2)      # this trade's own fill-to-stop distance


def test_short_breakout_reaching_its_target():
    (t,) = trades(day(bars={"10:00": DOWN, "10:20": (19960, 19961, 19949, 19950)}))
    assert (t.side, t.entry_price, t.sl_price, t.tp_price) == (Side.SHORT, 19989.75, 20010, 19950)
    assert (t.exit_type, t.exit_price) == (FillType.TAKE_PROFIT, 19950)


@pytest.mark.parametrize("first_break", [
    {"10:00": UP, "10:05": DOWN},                        # entered, then stopped at the low
    {"10:00": (20000, 20012, 19988, 20000)},             # both edges in one bar
])
def test_one_trade_a_day_even_after_a_stop_out(first_break):
    (t,) = trades(day(bars={**first_break, "10:30": UP, "10:40": DOWN}))
    assert (t.side, t.exit_type) == (Side.LONG, FillType.STOP_LOSS)


def test_the_two_days_are_independent():
    df = pd.concat([day(bars={"10:00": UP}), day("2024-02-07", bars={"10:00": DOWN})])
    assert [t.side for t in trades(df)] == [Side.LONG, Side.SHORT]


@pytest.mark.parametrize("minute,traded", [("09:45", True), ("11:29", True), ("11:30", False), ("14:00", False)])
def test_entry_window(minute, traded):
    got = trades(day(bars={minute: UP}))
    assert [et(t.entry_ts) for t in got] == ([minute] if traded else [])


def test_an_order_does_not_survive_a_data_gap_past_the_window():
    df = day(bars={"11:45": UP})
    gap = df.index.tz_convert("America/New_York").strftime("%H:%M")
    assert trades(df[(gap < "11:00") | (gap >= "11:45")]) == []


def test_later_window_start_misses_an_earlier_break_and_takes_the_next():
    (t,) = trades(day(bars={"09:46": UP, "10:00": DOWN}), window_start="09:50")
    assert (t.side, et(t.entry_ts)) == (Side.SHORT, "10:00")


def test_later_window_start_with_price_already_through_fills_at_the_open():
    held = {f"09:{m}": (20015, 20016, 20014, 20015) for m in range(46, 56)}
    (t,) = trades(day(bars=held), window_start="09:50")
    assert (et(t.entry_ts), t.entry_price, t.sl_price, t.tp_price) == ("09:50", 20015.25, 19990, 20050)


def test_early_close_day_is_flat_at_its_last_bar():
    df = pd.concat([
        day(bars={"10:00": UP, "12:59": (20004, 20006, 20003, 20005)}, last="12:59"),
        day("2024-02-07"),
    ])
    (t,) = trades(df)
    assert (t.exit_type, et(t.exit_ts), t.exit_price) == (FillType.SESSION_CLOSE_FLATTEN, "12:59", 20004.75)
    assert t.exit_ts.tz_convert("America/New_York").date().isoformat() == DAY


@pytest.mark.parametrize("date", ["2024-01-09", "2024-07-09", "2024-03-12"])   # winter, summer, US-only DST week
def test_times_are_new_york_wall_clock_across_dst(date):
    (t,) = trades(day(date, bars={"09:45": UP}))
    assert et(t.entry_ts) == "09:45"


def test_no_range_no_trade():
    assert trades(day(bars={"10:00": UP}, first="09:45")) == []
    assert trades(day(bars={"10:00": UP}, range_bars={})) == []   # a range of zero width


@pytest.mark.parametrize("risk,contracts", [(200, 5), (199, 4), (10_000, 50)])
def test_risk_sizing_uses_the_days_range(risk, contracts):
    (t,) = trades(day(bars={"10:00": UP}), contracts=None, risk_dollars=risk)
    assert t.contracts == contracts      # 20 points x $2 = $40 a contract, clamped at 50 micros


def test_risk_too_small_for_one_contract_means_no_trade():
    assert trades(day(bars={"10:00": UP}), contracts=None, risk_dollars=39) == []


@pytest.mark.parametrize("target_r,target", [(1.0, 20030), (2.0, 20050), (3.0, 20070)])
def test_reward_risk_is_a_parameter(target_r, target):
    (t,) = trades(day(bars={"10:00": UP}), target_r=target_r)
    assert t.tp_price == target


def test_a_target_between_ticks_is_rounded_away_from_the_entry():
    strategy = OpeningRangeBreakout(OpeningRangeConfig(target_r=1.5), load_contracts()["MNQ"])
    strategy.high, strategy.low = 20010.25, 19990.0          # 1.5 x 20.25 = 30.375
    assert strategy._target(Side.LONG, 20010.25) == 20040.75
    assert strategy._target(Side.SHORT, 19990.0) == 19959.5


def test_flat_time_is_the_earlier_of_the_strategys_and_the_accounts():
    topstep = load_prop_rules()
    assert a1_prop_rules(topstep, OpeningRangeConfig()).close_time == "15:55"
    assert a1_prop_rules(topstep, OpeningRangeConfig(flat_by="16:30")).close_time == topstep.close_time == "16:10"
    early = dataclasses.replace(topstep, close_time="15:00")
    assert a1_prop_rules(early, OpeningRangeConfig()).close_time == "15:00"


def test_the_shipped_config_is_the_logged_rule():
    cfg = load_opening_range_config()
    assert cfg == OpeningRangeConfig()
    assert (cfg.or_minutes, cfg.window_start_minute, cfg.window_end, cfg.target_r, cfg.contracts, cfg.flat_by) == (
        15, 9 * 60 + 45, "11:30", 2.0, 1, "15:55")


@pytest.mark.parametrize("bad", [
    {"contracts": 1, "risk_dollars": 100}, {"contracts": None}, {"target_r": 0}, {"or_minutes": 0},
    {"window_start": "09:40"}, {"window_end": "09:45"}, {"flat_by": "11:00"}, {"window_end": "1130"},
])
def test_config_validation(bad):
    with pytest.raises(ValueError):
        OpeningRangeConfig(**bad)
