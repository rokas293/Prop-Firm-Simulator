"""A3 (trend-day pullback), A4 (VWAP stretch reversion) and A5 (prior-day level break and retest) on hand-built 1-minute
bars: every rule of the logged definitions, one at a time. No market data. March and April 2024 are in US daylight time
(ET = UTC - 4); every bar is flat at FLAT unless a test says otherwise."""
from __future__ import annotations

import dataclasses
import datetime as dt

import pandas as pd
import pytest

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Side
from propbt.research.a1 import limits_off
from propbt.research.five_minute import run_five_minute
from propbt.strategy.five_minute import FiveMinuteStrategy, flat_prop_rules
from propbt.strategy.prior_day_break import (
    PriorDayBreakConfig,
    PriorDayBreakRetest,
    load_prior_day_break_config,
)
from propbt.strategy.trend_pullback import (
    TrendDayPullback,
    TrendPullbackConfig,
    load_trend_pullback_config,
)
from propbt.strategy.vwap_stretch import (
    VwapStretchConfig,
    VwapStretchReversion,
    load_vwap_stretch_config,
)

FLAT = 17000.0
TICK = 0.25
MINUTE = pd.Timedelta(minutes=1)
SPEC = load_contracts()["MNQ"]
# 14 weekdays, then the day under test (all in 2024, after the US clocks changed on 10 March)
PRIOR_DAYS = ["2024-03-11", "2024-03-12", "2024-03-13", "2024-03-14", "2024-03-15", "2024-03-18", "2024-03-19",
              "2024-03-20", "2024-03-21", "2024-03-22", "2024-03-25", "2024-03-26", "2024-03-27", "2024-03-28"]
DAY = "2024-04-01"


def utc(day: str, hhmm: str) -> pd.Timestamp:
    return pd.Timestamp(f"{day} {hhmm}", tz="America/New_York").tz_convert("UTC")


def market(days: list[str], ranges: dict[str, tuple[float, float]] | None = None, default_range=(50.0, 50.0),
           ) -> pd.DataFrame:
    """Flat 1-minute bars: for the last day from 18:00 ET the evening before to 17:00 ET, for each earlier day its
    regular session only (09:30-16:00; they are there for their ranges). Each day's regular session gets one bar at
    12:00 ET that reaches (up, down) from FLAT: the day's range is up + down (`ranges` per day)."""
    ranges = ranges or {}
    rows: dict[pd.Timestamp, tuple[float, ...]] = {}
    for day in days:
        previous = (pd.Timestamp(day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        start, end = (utc(previous, "18:00"), utc(day, "17:00")) if day == days[-1] else (utc(day, "09:30"), utc(day, "16:00"))
        for ts in pd.date_range(start, end, freq="min", inclusive="left"):
            rows[ts] = (FLAT, FLAT, FLAT, FLAT)
        up, down = ranges.get(day, default_range)
        rows[utc(day, "12:00")] = (FLAT, FLAT + up, FLAT - down, FLAT)
    frame = pd.DataFrame.from_dict(rows, orient="index", columns=["open", "high", "low", "close"]).sort_index()
    frame["volume"] = 10
    frame.index.name = "ts_event"
    return frame


def put(frame: pd.DataFrame, day: str, hhmm: str, bar: tuple[float, float, float, float]) -> None:
    frame.loc[utc(day, hhmm)] = (*bar, 10)


def five(frame: pd.DataFrame, day: str, start: str, high: float, low: float, close: float, open_: float | None = None,
         base: float | None = None) -> None:
    """The 1-minute bars of the 5-minute bar [start, start + 5): opens at `open_`, reaches `high` in the 2nd minute and
    `low` in the 3rd, closes at `close` (and sits at `base`, default the close, in between)."""
    base = close if base is None else base
    open_ = base if open_ is None else open_
    t = utc(day, start)
    for i in range(5):
        price = base if i else open_
        frame.loc[t + i * MINUTE] = (price, price, price, price, 10)
    frame.loc[t + 1 * MINUTE] = (base, high, base, base, 10)
    frame.loc[t + 2 * MINUTE] = (base, base, low, base, 10)
    frame.loc[t + 4 * MINUTE] = (close, max(close, base), min(close, base), close, 10)
    frame.sort_index(inplace=True)


def level_from(frame: pd.DataFrame, day: str, hhmm: str, price: float, until: str = "16:59") -> None:
    """Every bar from `hhmm` to `until` (inclusive) sits at `price`."""
    mask = (frame.index >= utc(day, hhmm)) & (frame.index <= utc(day, until))
    frame.loc[mask, ["open", "high", "low", "close"]] = price


def hold(frame: pd.DataFrame, day: str, hhmm: str, price: float) -> pd.DataFrame:
    """From `hhmm` on, the market stays at `price` and never touches a stop or target, except where a test says so."""
    level_from(frame, day, hhmm, price, "15:30")
    return frame


def trades_of(frame: pd.DataFrame, strategy: FiveMinuteStrategy, flat_by: str = "15:55"):
    return run_five_minute(frame, "MNQ", strategy, flat_by, limits_off(load_prop_rules())).trades


# ---------------------------------------------------------------------------------------------------------------------
# A3
# ---------------------------------------------------------------------------------------------------------------------

A3 = TrendPullbackConfig()


def a3(frame: pd.DataFrame, config: TrendPullbackConfig = A3):
    strategy = TrendDayPullback(config, SPEC)
    return trades_of(frame, strategy, config.flat_by), strategy


def ema_after(closes: list[float], n: int = 20) -> float:
    ema = closes[0]
    for c in closes[1:]:
        ema += 2.0 / (n + 1) * (c - ema)
    return ema


def up_day(move: float = 60.0, days=PRIOR_DAYS) -> pd.DataFrame:
    """14 sessions of range 100 (average daily range 100, so a trend day needs |move| >= 50), then a day that opens at
    FLAT and has closed at FLAT + move by 10:30. The 10:30 bar is the pullback: it dips to FLAT and closes at +40."""
    frame = market([*days, DAY])
    five(frame, DAY, "10:25", FLAT + move, FLAT, FLAT + move, base=FLAT + move)
    return frame


def pullback(frame: pd.DataFrame, start: str, high: float, low: float, close: float) -> None:
    five(frame, DAY, start, high, low, close)


def test_a_trend_up_day_buys_the_first_pullback_to_the_ema_at_the_next_open_with_the_logged_levels():
    frame = up_day()
    pullback(frame, "10:30", 17042.0, FLAT, FLAT + 40.0)
    hold(frame, DAY, "10:35", FLAT + 40.0)
    out, strategy = a3(frame)
    assert strategy.trend_days == {Side.LONG: 1, Side.SHORT: 0}
    assert len(out) == 1
    t = out[0]
    assert t.side is Side.LONG and t.entry_ts == utc(DAY, "10:35")
    assert t.entry_price == pytest.approx(FLAT + 40.0 + TICK)              # the next bar's open, a tick against us
    assert t.sl_price == pytest.approx(FLAT - TICK)                         # the bar's low minus a tick
    risk = (FLAT + 40.0) - (FLAT - TICK)                                    # from the bar's CLOSE, not the fill
    assert t.tp_price == pytest.approx(FLAT + 40.0 + 2 * risk)


def test_the_pullback_must_reach_the_ema_the_bar_s_own_close_included():
    frame = up_day()
    closes = [FLAT] * 400 + [FLAT + 60.0, FLAT + 40.0]                      # the EMA has settled at FLAT before the move
    ema = ema_after(closes)
    assert FLAT < ema < FLAT + 40.0
    pullback(frame, "10:30", FLAT + 45.0, ema + 0.25, FLAT + 40.0)           # stays a quarter point above the EMA: no touch
    hold(frame, DAY, "10:35", FLAT + 40.0)
    assert a3(frame)[0] == []
    pullback(frame, "10:30", FLAT + 45.0, ema, FLAT + 40.0)                  # touches it exactly: a pullback
    assert len(a3(frame)[0]) == 1


def test_a_bar_that_touches_the_ema_but_closes_below_it_is_not_the_signal_and_the_next_good_one_is():
    frame = up_day()
    five(frame, DAY, "10:30", FLAT + 10.0, FLAT - 20.0, FLAT - 10.0, base=FLAT)     # dips through and closes below
    pullback(frame, "10:35", FLAT + 50.0, FLAT - 5.0, FLAT + 30.0)
    hold(frame, DAY, "10:40", FLAT + 30.0)
    t = a3(frame)[0][0]
    assert t.entry_ts == utc(DAY, "10:40") and t.sl_price == pytest.approx(FLAT - 5.0 - TICK)


def test_a_trend_down_day_sells_the_first_rally_to_the_ema_the_mirror():
    frame = market([*PRIOR_DAYS, DAY])
    five(frame, DAY, "10:25", FLAT, FLAT - 60.0, FLAT - 60.0)
    pullback(frame, "10:30", FLAT, FLAT - 45.0, FLAT - 40.0)
    hold(frame, DAY, "10:35", FLAT - 40.0)
    out, strategy = a3(frame)
    t = out[0]
    assert strategy.trend_days == {Side.LONG: 0, Side.SHORT: 1}
    assert t.side is Side.SHORT and t.entry_ts == utc(DAY, "10:35")
    assert t.sl_price == pytest.approx(FLAT + TICK)
    assert t.tp_price == pytest.approx(FLAT - 40.0 - 2 * (FLAT + TICK - (FLAT - 40.0)))


@pytest.mark.parametrize("move, trades", [(49.75, 0), (50.0, 1)])
def test_a_trend_day_needs_half_the_average_daily_range_exactly(move, trades):
    frame = up_day(move)
    pullback(frame, "10:30", FLAT + 45.0, FLAT, FLAT + 40.0)
    hold(frame, DAY, "10:35", FLAT + 40.0)
    assert len(a3(frame)[0]) == trades


def test_the_average_daily_range_is_the_previous_14_sessions_not_the_older_ones_and_not_today():
    # an older, huge session (before the 14) must not count; the 14 average 100
    older = "2024-03-08"
    frame = market([older, *PRIOR_DAYS, DAY], ranges={older: (4000.0, 4000.0)})
    five(frame, DAY, "10:25", FLAT + 60.0, FLAT, FLAT + 60.0)
    pullback(frame, "10:30", FLAT + 45.0, FLAT, FLAT + 40.0)
    hold(frame, DAY, "10:35", FLAT + 40.0)
    assert len(a3(frame)[0]) == 1
    # a session in the 14 that is huge does count: the average is 100 + 3900 / 14 = 378.6, half of it is 189
    big = market([*PRIOR_DAYS, DAY], ranges={PRIOR_DAYS[0]: (2000.0, 2000.0)})
    five(big, DAY, "10:25", FLAT + 60.0, FLAT, FLAT + 60.0)
    pullback(big, "10:30", FLAT + 45.0, FLAT, FLAT + 40.0)
    hold(big, DAY, "10:35", FLAT + 40.0)
    assert a3(big)[0] == []
    # today's own range (a 600 point spike at 10:00 is already in the day's high and low) is not in the average
    spiky = up_day()
    put(spiky, DAY, "10:00", (FLAT, FLAT + 600.0, FLAT - 600.0, FLAT))
    pullback(spiky, "10:30", FLAT + 45.0, FLAT, FLAT + 40.0)
    hold(spiky, DAY, "10:35", FLAT + 40.0)
    assert len(a3(spiky)[0]) == 1


def test_with_fewer_than_14_earlier_sessions_there_is_no_trade():
    frame = up_day(days=PRIOR_DAYS[1:])
    pullback(frame, "10:30", FLAT + 45.0, FLAT, FLAT + 40.0)
    hold(frame, DAY, "10:35", FLAT + 40.0)
    assert a3(frame)[0] == []


def test_the_pullback_bar_must_end_by_2pm():
    on_time = up_day()
    pullback(on_time, "13:55", FLAT + 100.0, FLAT + 55.0, FLAT + 80.0)       # ends 14:00
    level_from(on_time, DAY, "10:30", FLAT + 60.0, "13:54")
    hold(on_time, DAY, "14:00", FLAT + 80.0)
    assert a3(on_time)[0][0].entry_ts == utc(DAY, "14:00")
    late = up_day()
    pullback(late, "14:00", FLAT + 100.0, FLAT + 55.0, FLAT + 80.0)          # ends 14:05
    level_from(late, DAY, "10:30", FLAT + 60.0, "13:59")
    hold(late, DAY, "14:05", FLAT + 80.0)
    assert a3(late)[0] == []


def test_a_pullback_with_under_a_point_of_risk_is_skipped_and_the_trend_day_has_no_second_chance():
    config = dataclasses.replace(A3, ema_bars=2)            # a fast EMA, so a bar can touch it at the day's new level
    frame = up_day()
    level_from(frame, DAY, "10:30", FLAT + 40.0, "10:59")
    five(frame, DAY, "11:00", FLAT + 40.5, FLAT + 40.0, FLAT + 40.5, base=FLAT + 40.0)    # low 17040, close 17040.5
    level_from(frame, DAY, "11:05", FLAT + 40.5, "11:59")
    five(frame, DAY, "12:00", FLAT + 45.0, FLAT + 20.0, FLAT + 45.0)                       # a proper pullback, later
    hold(frame, DAY, "12:05", FLAT + 45.0)
    out, strategy = a3(frame, config)
    # the first pullback bar's stop is 17039.75: risk 0.75 points, skipped; the one at 12:00 is not considered
    assert out == [] and strategy.skipped == [(dt.date(2024, 4, 1), "risk")]
    proper = up_day()
    level_from(proper, DAY, "10:30", FLAT + 40.5, "11:59")
    five(proper, DAY, "12:00", FLAT + 45.0, FLAT + 20.0, FLAT + 45.0)
    hold(proper, DAY, "12:05", FLAT + 45.0)
    assert [t.entry_ts for t in a3(proper, config)[0]] == [utc(DAY, "12:05")]


def test_one_trade_a_day_flat_at_1555_when_neither_stop_nor_target_is_reached():
    frame = up_day()
    pullback(frame, "10:30", FLAT + 42.0, FLAT, FLAT + 40.0)
    level_from(frame, DAY, "10:35", FLAT + 40.0)
    t = a3(frame)[0][0]
    assert t.exit_type is FillType.SESSION_CLOSE_FLATTEN and t.exit_ts == utc(DAY, "15:54")


def test_the_a3_config_file_is_the_logged_rule():
    c = load_trend_pullback_config()
    assert (c.trend_time, c.window_end, c.move_adr_fraction, c.adr_sessions, c.ema_bars, c.target_r, c.stop_ticks,
            c.min_risk_points, c.flat_by, c.contracts) == ("10:30", "14:00", 0.5, 14, 20, 2.0, 1, 1.0, "15:55", 1)


# ---------------------------------------------------------------------------------------------------------------------
# A4
# ---------------------------------------------------------------------------------------------------------------------

A4 = VwapStretchConfig()
LEAD = [FLAT, FLAT + 10, FLAT - 10, FLAT + 10, FLAT - 10, FLAT]            # 09:30 ... 09:55, one price per 5-minute bar


def a4(frame: pd.DataFrame, config: VwapStretchConfig = A4):
    strategy = VwapStretchReversion(config, SPEC)
    return trades_of(frame, strategy, config.flat_by), strategy


def stretch_day(prices: list[float], lead: list[float] = LEAD, day: str = DAY) -> pd.DataFrame:
    """A day whose 5-minute bars from 09:30 sit at the given prices (all bars flat, so typical price = price), equal
    volume; after the last one the market stays at its price."""
    frame = market([day])
    for i, price in enumerate([*lead, *prices]):
        minute = 9 * 60 + 30 + 5 * i
        five(frame, day, f"{minute // 60:02d}:{minute % 60:02d}", price, price, price)
    last = 9 * 60 + 30 + 5 * (len(lead) + len(prices))
    hold(frame, day, f"{last // 60:02d}:{last % 60:02d}", prices[-1])
    return frame


def test_a_close_beyond_the_upper_band_then_back_inside_shorts_the_vwap_with_the_logged_levels():
    # After 10:00 (17040): n 7, VWAP 17005.714, sigma 15.908, band 17037.53: beyond. After 10:05 (17030): n 8, VWAP
    # 17008.75, sigma 16.909, band 17042.57: back inside. Stop above the highest high so far (17040) + a tick.
    frame = stretch_day([FLAT + 40.0, FLAT + 30.0])
    out, strategy = a4(frame)
    assert strategy.excursions == {Side.SHORT: 1, Side.LONG: 0} and len(out) == 1
    t = out[0]
    assert t.side is Side.SHORT and t.entry_ts == utc(DAY, "10:10")
    assert t.entry_price == pytest.approx(FLAT + 30.0 - TICK)
    assert t.sl_price == pytest.approx(FLAT + 40.0 + TICK)
    assert t.tp_price == pytest.approx(FLAT + 8.75)                         # the VWAP at the decision, from the close
    assert (FLAT + 30.0 - t.tp_price) > (t.sl_price - (FLAT + 30.0))        # more than 1R away, so taken


def test_the_lower_band_is_the_mirror_and_goes_long():
    frame = stretch_day([FLAT - 40.0, FLAT - 30.0])
    t = a4(frame)[0][0]
    assert t.side is Side.LONG and t.entry_ts == utc(DAY, "10:10")
    assert t.sl_price == pytest.approx(FLAT - 40.0 - TICK) and t.tp_price == pytest.approx(FLAT - 8.75)


def test_the_stop_is_the_extreme_of_the_whole_excursion_through_the_bar_that_ends_it():
    # 17040, then higher at 17070 (the band is 17065.65 by then: still beyond), then back inside at 17030
    frame = stretch_day([FLAT + 40.0, FLAT + 70.0, FLAT + 30.0])
    out, strategy = a4(frame, dataclasses.replace(A4, min_reward_r=0.0))
    assert strategy.excursions[Side.SHORT] == 1
    assert out[0].entry_ts == utc(DAY, "10:15") and out[0].sl_price == pytest.approx(FLAT + 70.0 + TICK)
    # the ending bar's own high counts: it reaches 17050 before closing back inside
    frame = stretch_day([FLAT + 40.0, FLAT + 30.0])
    five(frame, DAY, "10:05", FLAT + 50.0, FLAT + 30.0, FLAT + 30.0)
    hold(frame, DAY, "10:10", FLAT + 30.0)
    assert a4(frame, dataclasses.replace(A4, min_reward_r=0.0))[0][0].sl_price == pytest.approx(FLAT + 50.0 + TICK)


def test_a_target_under_the_minimum_reward_is_skipped_and_uses_up_that_side():
    # Back inside at 17036: the VWAP is 17009.5, 26.5 points away, against a risk of 4.25: 6.2R
    frame = stretch_day([FLAT + 40.0, FLAT + 36.0])
    assert len(a4(frame, dataclasses.replace(A4, min_reward_r=6.0))[0]) == 1
    out, strategy = a4(frame, dataclasses.replace(A4, min_reward_r=6.3))
    assert out == [] and strategy.skipped == [(dt.date(2024, 4, 1), "reward")]


def test_a_target_on_the_wrong_side_of_the_close_is_skipped():
    frame = stretch_day([FLAT + 40.0, FLAT - 25.0])           # drops from beyond the upper band to below the VWAP
    out, strategy = a4(frame, dataclasses.replace(A4, min_reward_r=0.0))
    assert out == [] and strategy.skipped == [(dt.date(2024, 4, 1), "target on the wrong side")]


def test_only_the_first_excursion_per_side_is_considered():
    # the first excursion is skipped for reward; a later one on the same side is not taken
    frame = stretch_day([FLAT + 40.0, FLAT + 36.0, FLAT + 36.0, FLAT + 80.0, FLAT + 30.0])
    out, strategy = a4(frame, dataclasses.replace(A4, min_reward_r=6.3))
    assert out == [] and strategy.excursions[Side.SHORT] == 1 and len(strategy.skipped) == 1


def test_an_excursion_that_starts_before_10_does_not_count_and_one_that_ends_after_3pm_does_not_count():
    config = dataclasses.replace(A4, min_reward_r=0.0)
    early = stretch_day([FLAT + 70.0, FLAT + 30.0], lead=LEAD[:5])                  # the 17070 bar is the 09:55 bar
    assert a4(early, config)[0] == []
    assert len(a4(early, dataclasses.replace(config, window_start="09:30"))[0]) == 1
    # 10:00 + 58 flat bars: the excursion is the 14:50 bar and the bar back inside is the 14:55 bar, which ends at 15:00
    on_time = stretch_day([*([FLAT] * 58), FLAT + 40.0, FLAT + 5.0])
    assert a4(on_time, config)[0][0].entry_ts == utc(DAY, "15:00")
    late = stretch_day([*([FLAT] * 59), FLAT + 40.0, FLAT + 5.0])                   # the bar back inside ends at 15:05
    assert a4(late, config)[0] == []


def test_a_setup_with_under_the_minimum_risk_is_skipped():
    frame = stretch_day([FLAT + 40.0, FLAT + 30.0])
    out, strategy = a4(frame, dataclasses.replace(A4, min_risk_points=50.0))
    assert out == [] and strategy.skipped == [(dt.date(2024, 4, 1), "risk")]


def test_the_vwap_starts_at_0930_and_ignores_the_overnight_bars():
    # An overnight spike must not move the VWAP: the same trade as the plain day
    plain = a4(stretch_day([FLAT + 40.0, FLAT + 30.0]))[0][0]
    frame = stretch_day([FLAT + 40.0, FLAT + 30.0])
    put(frame, DAY, "03:00", (FLAT, FLAT + 500.0, FLAT - 500.0, FLAT))
    assert a4(frame)[0][0].tp_price == pytest.approx(plain.tp_price)


def test_the_a4_config_file_is_the_logged_rule():
    c = load_vwap_stretch_config()
    assert (c.window_start, c.window_end, c.band_sigmas, c.min_reward_r, c.stop_ticks, c.min_risk_points, c.flat_by,
            c.contracts) == ("10:00", "15:00", 2.0, 1.0, 1, 1.0, "15:55", 1)


# ---------------------------------------------------------------------------------------------------------------------
# A5
# ---------------------------------------------------------------------------------------------------------------------

A5 = PriorDayBreakConfig()
PDH, PDL = FLAT + 20.0, FLAT - 20.0
SESSIONS = ["2024-03-28", "2024-03-29", DAY]                                    # a Thursday, a Friday, a Monday
FRIDAY, MONDAY = "2024-03-29", DAY


def a5(frame: pd.DataFrame, config: PriorDayBreakConfig = A5, roll_opens=()):
    strategy = PriorDayBreakRetest(config, SPEC, roll_opens)
    return trades_of(frame, strategy, config.flat_by), strategy


def level_day() -> pd.DataFrame:
    """Friday's regular session has the high 17020 and the low 16980; Monday is flat at FLAT until a test says so."""
    return market(SESSIONS, ranges={"2024-03-28": (500.0, 500.0), FRIDAY: (20.0, 20.0), MONDAY: (0.0, 0.0)})


def test_a_retest_of_the_prior_day_high_after_a_break_goes_long_at_the_next_open_with_the_logged_levels():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH - 2.0, PDH + 10.0)                  # the break: closes above
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH + 0.25, PDH + 8.0)                  # low one tick above: the retest
    hold(frame, MONDAY, "09:55", PDH + 8.0)
    out, _ = a5(frame)
    assert len(out) == 1
    t = out[0]
    assert t.side is Side.LONG and t.entry_ts == utc(MONDAY, "09:55")
    assert t.entry_price == pytest.approx(PDH + 8.0 + TICK)
    assert t.sl_price == pytest.approx(PDH + 0.25 - TICK)
    assert t.tp_price == pytest.approx(PDH + 8.0 + 2 * (PDH + 8.0 - t.sl_price))


def test_the_retest_may_go_below_the_level_and_must_close_back_above_it():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH - 6.0, PDH - 1.0)                   # through it and closes below: no
    five(frame, MONDAY, "09:55", PDH + 12.0, PDH - 6.0, PDH + 4.0)                   # through it and closes above: yes
    hold(frame, MONDAY, "10:00", PDH + 4.0)
    t = a5(frame)[0][0]
    assert t.entry_ts == utc(MONDAY, "10:00") and t.sl_price == pytest.approx(PDH - 6.0 - TICK)


def test_a_low_two_ticks_above_the_level_is_not_a_retest():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH + 0.5, PDH + 8.0)
    hold(frame, MONDAY, "09:55", PDH + 8.0)
    assert a5(frame)[0] == []


def test_the_break_bar_cannot_be_its_own_retest():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH - 3.0, PDH + 10.0)                  # dips to the level and closes above
    hold(frame, MONDAY, "09:50", PDH + 10.0)
    assert a5(frame)[0] == []


def test_a_retest_of_the_prior_day_low_after_a_break_below_goes_short_the_mirror():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDL + 2.0, PDL - 12.0, PDL - 10.0)
    five(frame, MONDAY, "09:50", PDL - 0.25, PDL - 12.0, PDL - 8.0)
    hold(frame, MONDAY, "09:55", PDL - 8.0)
    t = a5(frame)[0][0]
    assert t.side is Side.SHORT and t.entry_ts == utc(MONDAY, "09:55")
    assert t.sl_price == pytest.approx(PDL - 0.25 + TICK)
    assert t.tp_price == pytest.approx(PDL - 8.0 - 2 * (t.sl_price - (PDL - 8.0)))


def test_the_levels_are_the_previous_regular_session_not_the_overnight_and_not_the_older_day():
    frame = level_day()
    put(frame, MONDAY, "03:00", (FLAT, FLAT + 300.0, FLAT - 300.0, FLAT))           # overnight: not a level
    put(frame, FRIDAY, "17:30", (FLAT, FLAT, FLAT, FLAT))
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH + 0.25, PDH + 8.0)
    hold(frame, MONDAY, "09:55", PDH + 8.0)
    assert len(a5(frame)[0]) == 1                  # Thursday's +-500 (older) and the overnight spike are not the levels


def test_a_break_before_0945_does_not_count_and_the_retest_bar_must_end_by_1pm():
    early = level_day()
    five(early, MONDAY, "09:40", PDH + 12.0, PDH, PDH + 10.0)                        # the break is before the window
    five(early, MONDAY, "09:50", PDH + 12.0, PDH + 0.25, PDH + 8.0)
    hold(early, MONDAY, "09:55", PDH + 8.0)
    assert a5(early)[0] == []
    assert len(a5(early, dataclasses.replace(A5, window_start="09:30"))[0]) == 1
    on_time = level_day()
    five(on_time, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    level_from(on_time, MONDAY, "09:50", PDH + 10.0, "12:54")
    five(on_time, MONDAY, "12:55", PDH + 12.0, PDH + 0.25, PDH + 8.0)                # ends 13:00
    hold(on_time, MONDAY, "13:00", PDH + 8.0)
    assert a5(on_time)[0][0].entry_ts == utc(MONDAY, "13:00")
    late = level_day()
    five(late, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    level_from(late, MONDAY, "09:50", PDH + 10.0, "12:59")
    five(late, MONDAY, "13:00", PDH + 12.0, PDH + 0.25, PDH + 8.0)                   # ends 13:05
    hold(late, MONDAY, "13:05", PDH + 8.0)
    assert a5(late)[0] == []


def test_a_retest_with_under_a_point_of_risk_is_skipped_and_uses_up_that_side_but_the_other_side_stays_open():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 1.0, PDH + 0.25, PDH + 0.75)                  # stop PDH, risk 0.75: skipped
    five(frame, MONDAY, "09:55", PDH + 12.0, PDH + 0.25, PDH + 8.0)                  # a proper retest: not considered
    level_from(frame, MONDAY, "10:00", PDL - 10.0, "10:59")                          # then a break below the low ...
    five(frame, MONDAY, "11:00", PDL + 2.0, PDL - 12.0, PDL - 8.0)
    five(frame, MONDAY, "11:05", PDL - 0.25, PDL - 12.0, PDL - 8.0)                  # ... and its retest
    hold(frame, MONDAY, "11:10", PDL - 8.0)
    out, strategy = a5(frame)
    assert strategy.skipped == [(dt.date(2024, 4, 1), "risk")]
    assert len(out) == 1 and out[0].side is Side.SHORT


def test_one_trade_a_day_the_first_retest_in_time_takes_it():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH + 0.25, PDH + 8.0)
    level_from(frame, MONDAY, "09:55", PDL - 10.0, "10:59")
    five(frame, MONDAY, "11:00", PDL + 2.0, PDL - 12.0, PDL - 8.0)
    five(frame, MONDAY, "11:05", PDL - 0.25, PDL - 12.0, PDL - 8.0)
    hold(frame, MONDAY, "11:10", PDL - 8.0)
    assert [t.side for t in a5(frame)[0]] == [Side.LONG]


def test_no_trade_when_the_contract_changed_after_the_prior_session():
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH + 0.25, PDH + 8.0)
    hold(frame, MONDAY, "09:55", PDH + 8.0)
    sunday_open = utc("2024-03-31", "18:00")                                         # the new contract opens on Sunday
    out, strategy = a5(frame, roll_opens=[sunday_open])
    assert out == [] and strategy.roll_days == [dt.date(2024, 4, 1)]
    elsewhere = [utc("2024-03-15", "18:00")]                                         # a roll long before: no effect
    assert len(a5(frame, roll_opens=elsewhere)[0]) == 1


def test_the_a5_config_file_is_the_logged_rule():
    c = load_prior_day_break_config()
    assert (c.window_start, c.window_end, c.retest_ticks, c.target_r, c.stop_ticks, c.min_risk_points, c.flat_by,
            c.contracts) == ("09:45", "13:00", 1, 2.0, 1, 1.0, "15:55", 1)


# ---------------------------------------------------------------------------------------------------------------------
# no look-ahead, for all three
# ---------------------------------------------------------------------------------------------------------------------

def _a3_day() -> pd.DataFrame:
    frame = up_day()
    pullback(frame, "10:30", FLAT + 42.0, FLAT, FLAT + 40.0)
    hold(frame, DAY, "10:35", FLAT + 40.0)
    return frame


def _a4_day() -> pd.DataFrame:
    return stretch_day([FLAT + 40.0, FLAT + 30.0])


def _a5_day() -> pd.DataFrame:
    frame = level_day()
    five(frame, MONDAY, "09:45", PDH + 12.0, PDH, PDH + 10.0)
    five(frame, MONDAY, "09:50", PDH + 12.0, PDH + 0.25, PDH + 8.0)
    hold(frame, MONDAY, "09:55", PDH + 8.0)
    return frame


CASES = {
    "a3": (_a3_day, lambda: TrendDayPullback(A3, SPEC), utc(DAY, "10:34")),
    "a4": (_a4_day, lambda: VwapStretchReversion(A4, SPEC), utc(DAY, "10:09")),
    "a5": (_a5_day, lambda: PriorDayBreakRetest(A5, SPEC), utc(MONDAY, "09:54")),
}


class Leaky:
    """Planted look-ahead: keeps an order only if the next half hour's bars reach its target."""

    def __init__(self, inner, frame: pd.DataFrame):
        self.inner, self.frame = inner, frame

    def on_bar(self, state):
        ahead = self.frame.loc[state.bar.ts: state.bar.ts + 30 * MINUTE]
        reached = {Side.LONG: lambda o: ahead["high"].max() >= o.tp_price,
                   Side.SHORT: lambda o: ahead["low"].min() <= o.tp_price}
        return [o for o in self.inner.on_bar(state) if reached[o.side](o)]


def _orders(frame: pd.DataFrame, strategy) -> dict:
    calls: dict = {}

    class Recording:
        def on_bar(self, state):
            calls[state.bar.ts] = tuple(strategy.on_bar(state))
            return list(calls[state.bar.ts])

    run_backtest(
        frame, symbol="MNQ", strategy=Recording(), contracts=load_contracts(),
        prop_rules_config=flat_prop_rules(limits_off(load_prop_rules()), "15:55"), sessions_config=load_sessions(),
        slippage_ticks=load_execution().slippage_ticks,
    )
    return {ts: o for ts, o in calls.items() if o}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_decision_is_the_same_with_or_without_the_future_and_a_planted_leak_is_caught(name):
    make_frame, make_strategy, decision_bar = CASES[name]
    frame = make_frame()
    honest = _orders(frame, make_strategy())
    assert list(honest) == [decision_bar]                      # the decision is made on the bar's last minute
    cut = frame.loc[: decision_bar]
    assert _orders(cut, make_strategy()) == honest             # truncated right at the decision: the same order
    # the future after the decision, rewritten: the same order
    garbage = frame.copy()
    after = garbage.index > decision_bar
    garbage.loc[after, ["open", "high", "low", "close"]] = [[FLAT + 900.0, FLAT + 950.0, FLAT - 950.0, FLAT + 900.0]] * after.sum()
    assert _orders(garbage, make_strategy()) == honest
    # the leaky strategy keeps its order only while the future is there, so the check is not vacuous
    order = next(iter(honest.values()))[0]
    reach = frame.copy()
    reach.loc[decision_bar + MINUTE * 6, ["open", "high", "low", "close"]] = order.tp_price
    assert _orders(reach, Leaky(make_strategy(), reach)).keys() == honest.keys()
    assert _orders(cut, Leaky(make_strategy(), cut)) != _orders(reach, Leaky(make_strategy(), reach))
