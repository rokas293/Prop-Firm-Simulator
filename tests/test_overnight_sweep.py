"""A2 (propbt/strategy/overnight_sweep.py) on hand-built 1-minute bars: every rule of the logged port, one at a time.
No market data. Tuesday 2024-03-12 is in US daylight time, so ET = UTC - 4: the overnight range is 22:00 UTC Monday
to 13:30 UTC Tuesday."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Side
from propbt.research.a1 import limits_off
from propbt.research.a2 import run_a2
from propbt.strategy.overnight_sweep import (
    OvernightSweepConfig,
    OvernightSweepReclaim,
    a2_prop_rules,
)

FLAT = 17000.0
OVERNIGHT_HIGH, OVERNIGHT_LOW = 17010.0, 16990.0
TICK = 0.25
CONFIG = OvernightSweepConfig()
MINUTE = pd.Timedelta(minutes=1)


def utc(day: str, hhmm: str) -> pd.Timestamp:
    """An ET wall-clock time in March 2024 (daylight time) as UTC."""
    return pd.Timestamp(f"{day} {hhmm}", tz="America/New_York").tz_convert("UTC")


def market(days=("2024-03-12",), overrides=None, overnight=(OVERNIGHT_HIGH, OVERNIGHT_LOW)) -> pd.DataFrame:
    """Flat 1-minute bars from 18:00 ET the evening before the first day to 17:00 ET of the last, with an overnight
    range of `overnight` set by one bar at 03:00 ET each day. `overrides`: {(day, 'HH:MM'): (open, high, low, close)}."""
    overrides = overrides or {}
    rows: dict[pd.Timestamp, tuple[float, ...]] = {}
    for day in days:
        previous = (pd.Timestamp(day) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        start, end = utc(previous, "18:00"), utc(day, "17:00")
        for ts in pd.date_range(start, end, freq="min", inclusive="left"):
            rows.setdefault(ts, (FLAT, FLAT, FLAT, FLAT))
        rows[utc(day, "03:00")] = (FLAT, overnight[0], overnight[1], FLAT)
    for (day, hhmm), bar in overrides.items():
        rows[utc(day, hhmm)] = bar
    frame = pd.DataFrame.from_dict(rows, orient="index", columns=["open", "high", "low", "close"]).sort_index()
    frame["volume"] = 10
    frame.index.name = "ts_event"
    return frame


def five_minute(day: str, start: str, high: float, low: float, close: float, base: float = FLAT) -> dict:
    """The 1-minute bars of one 5-minute bar [start, start+5): the extremes on the 2nd and 3rd minute, `close` on the
    last, `base` elsewhere (so every 1-minute bar sits inside the 5-minute bar's range)."""
    t = utc(day, start)
    bars = {}
    for i in range(5):
        price = base if i < 4 else close
        bars[t + i * MINUTE] = (price, price, price, price)
    bars[t + 1 * MINUTE] = (base, high, base, base)
    bars[t + 2 * MINUTE] = (base, base, low, base)
    bars[t + 4 * MINUTE] = (close, max(close, base), min(close, base), close)
    return bars


def with_bars(frame: pd.DataFrame, *pieces: dict) -> pd.DataFrame:
    out = frame.copy()
    for piece in pieces:
        for ts, bar in piece.items():
            out.loc[ts] = (*bar, 10)
    return out.sort_index()


def run(frame: pd.DataFrame, config: OvernightSweepConfig = CONFIG):
    return run_a2(frame, config, limits_off(load_prop_rules()))


def short_reclaim_day(**kw) -> pd.DataFrame:
    """09:30-09:35 sweeps the overnight high (to 17015) and closes back inside at 17005."""
    return with_bars(market(**kw), five_minute("2024-03-12", "09:30", 17015.0, 17005.0, 17005.0, base=17005.0))


def test_a_short_sweep_and_reclaim_enters_at_the_next_open_with_the_logged_levels():
    out = run(short_reclaim_day())
    assert len(out.trades) == 1
    t = out.trades[0]
    assert t.side is Side.SHORT and t.entry_ts == utc("2024-03-12", "09:35")
    assert t.entry_price == pytest.approx(FLAT - TICK)              # the next bar's open (flat 17000), a tick against us
    stop = 17015.0 + TICK                                           # the sweep's extreme plus a tick
    assert t.sl_price == pytest.approx(stop)
    risk = stop - 17005.0                                           # from the reclaim CLOSE, not the fill
    assert t.tp_price == pytest.approx(17005.0 - 2 * risk)


def test_a_long_sweep_and_reclaim_is_the_mirror():
    frame = with_bars(market(), five_minute("2024-03-12", "09:30", 16995.0, 16985.0, 16995.0, base=16995.0))
    t = run(frame).trades[0]
    assert t.side is Side.LONG and t.entry_ts == utc("2024-03-12", "09:35")
    assert t.sl_price == pytest.approx(16985.0 - TICK)
    assert t.tp_price == pytest.approx(16995.0 + 2 * (16995.0 - (16985.0 - TICK)))


def test_the_reclaim_can_come_on_a_later_bar_and_the_stop_covers_every_bar_up_to_and_including_it():
    frame = with_bars(
        market(),
        five_minute("2024-03-12", "09:30", 17015.0, 17011.0, 17012.0, base=17012.0),     # swept, still above
        five_minute("2024-03-12", "09:35", 17020.0, 17008.0, 17008.0, base=17012.0),     # higher, then back inside
    )
    t = run(frame).trades[0]
    assert t.entry_ts == utc("2024-03-12", "09:40") and t.sl_price == pytest.approx(17020.0 + TICK)


def test_no_decision_before_the_five_minute_bar_is_complete():
    frame = short_reclaim_day()
    # Up to 09:33 the 09:30 bar is not complete; up to 09:34 it is, but there is no next bar to fill on.
    for last_bar in ("09:33", "09:34"):
        assert run(frame.loc[: utc("2024-03-12", last_bar)]).trades == []
    assert run(frame).trades[0].entry_ts == utc("2024-03-12", "09:35")


def test_the_future_cannot_change_the_decision():
    base = short_reclaim_day()
    later = with_bars(base, {utc("2024-03-12", "09:41") + i * MINUTE: (17100.0, 17200.0, 16800.0, 17100.0)
                              for i in range(30)})
    a, b = run(base).trades[0], run(later).trades[0]
    assert (a.entry_ts, a.side, a.entry_price, a.sl_price, a.tp_price) == (b.entry_ts, b.side, b.entry_price,
                                                                           b.sl_price, b.tp_price)


def test_the_reclaim_bar_must_end_by_eleven():
    late = with_bars(market(), five_minute("2024-03-12", "10:55", 17015.0, 17005.0, 17005.0, base=17005.0))
    assert run(late).trades[0].entry_ts == utc("2024-03-12", "11:00")       # ends at 11:00: allowed
    too_late = with_bars(market(), five_minute("2024-03-12", "11:00", 17015.0, 17005.0, 17005.0, base=17005.0))
    assert run(too_late).trades == []


def test_a_reclaim_with_under_a_point_of_risk_is_skipped_and_uses_up_that_side():
    # Sweep to 17010.25, close 17009.75: stop 17010.50, risk 0.75 points: skipped.
    tiny = five_minute("2024-03-12", "09:30", 17010.25, 17009.75, 17009.75, base=17009.75)
    # A later, proper reclaim on the same side is not considered ("only the first reclaim per side").
    proper = five_minute("2024-03-12", "09:40", 17020.0, 17005.0, 17005.0, base=17005.0)
    assert run(with_bars(market(), tiny, proper)).trades == []
    # A risk of exactly one point is taken.
    exact = five_minute("2024-03-12", "09:30", 17010.25, 17008.0, 17009.25, base=17009.25)    # stop 17010.50, risk 1.25
    assert len(run(with_bars(market(), exact)).trades) == 1


def test_one_trade_a_day_and_the_first_reclaim_in_time_takes_it():
    short = five_minute("2024-03-12", "09:30", 17015.0, 17005.0, 17005.0, base=17005.0)
    long_ = five_minute("2024-03-12", "10:00", 16995.0, 16985.0, 16995.0, base=16995.0)
    out = run(with_bars(market(), short, long_))
    assert [t.side for t in out.trades] == [Side.SHORT]


def test_a_bar_that_reclaims_both_sides_takes_no_trade_and_is_counted():
    both = five_minute("2024-03-12", "09:30", 17015.0, 16985.0, 17000.0, base=17000.0)     # through both, back inside
    out = run(with_bars(market(), both))
    assert out.trades == [] and out.double_reclaim_days == [dt.date(2024, 3, 12)]


def test_the_overnight_range_starts_at_18_00_the_evening_before_and_not_at_the_previous_rth():
    # Tuesday afternoon spikes to 17100, but Wednesday's overnight range starts at 18:00 Tuesday.
    spike = {("2024-03-12", "15:00"): (FLAT, 17100.0, FLAT, FLAT)}
    frame = market(days=("2024-03-12", "2024-03-13"), overrides=spike)
    frame = with_bars(frame, five_minute("2024-03-13", "09:30", 17015.0, 17005.0, 17005.0, base=17005.0))
    out = run(frame)
    assert [t.entry_ts for t in out.trades] == [utc("2024-03-13", "09:35")]


def test_the_overnight_range_includes_the_evening_session_from_18_00():
    evening = {("2024-03-11", "18:00"): (FLAT, 17050.0, FLAT, FLAT)}        # a high right at the 18:00 open
    frame = with_bars(market(overrides=evening), five_minute("2024-03-12", "09:30", 17015.0, 17005.0, 17005.0,
                                                              base=17005.0))
    assert run(frame).trades == []                                          # the range high is 17050: no sweep


def test_flat_by_15_55_closes_a_position_that_neither_stop_nor_target_reached():
    out = run(short_reclaim_day())
    t = out.trades[0]
    assert t.exit_type is FillType.SESSION_CLOSE_FLATTEN
    assert t.exit_ts == utc("2024-03-12", "15:54")                           # the last bar before 15:55


def test_the_tv_aligned_flat_time_is_a_setting_not_a_default():
    config = OvernightSweepConfig(flat_by="16:00")
    t = run(short_reclaim_day(), config).trades[0]
    assert t.exit_ts > utc("2024-03-12", "15:54")


def test_the_target_is_hit_when_price_reaches_it():
    risk = 17015.25 - 17005.0
    target = 17005.0 - 2 * risk
    run_down = {utc("2024-03-12", "09:41"): (17005.0, 17005.0, target - 1.0, target - 1.0)}
    t = run(with_bars(short_reclaim_day(), run_down)).trades[0]
    assert t.exit_type is FillType.TAKE_PROFIT and t.exit_price == pytest.approx(target)
    assert t.realized_pnl == pytest.approx((t.entry_price - target) * 2.0 - t.commission)


def test_the_config_file_is_the_logged_rule():
    from propbt.strategy.overnight_sweep import load_overnight_sweep_config

    c = load_overnight_sweep_config()
    assert (c.window_end, c.target_r, c.stop_ticks, c.min_risk_points, c.flat_by, c.contracts) == (
        "11:00", 2.0, 1, 1.0, "15:55", 1)
    assert load_contracts()["MNQ"].tick_size == TICK


class LeakyReclaim(OvernightSweepReclaim):
    """Planted look-ahead: keeps an order only if the NEXT half hour's bars reach its target."""

    def __init__(self, frame: pd.DataFrame):
        super().__init__(CONFIG, load_contracts()["MNQ"])
        self.frame = frame

    def on_bar(self, state):
        ahead = self.frame.loc[state.bar.ts: state.bar.ts + 30 * MINUTE]
        reached = {Side.LONG: lambda o: ahead["high"].max() >= o.tp_price,
                   Side.SHORT: lambda o: ahead["low"].min() <= o.tp_price}
        return [o for o in super().on_bar(state) if reached[o.side](o)]


def _orders(frame: pd.DataFrame, strategy) -> dict:
    calls: dict = {}

    class Recording:
        def on_bar(self, state):
            calls[state.bar.ts] = tuple(strategy.on_bar(state))
            return list(calls[state.bar.ts])

    run_backtest(
        frame, symbol="MNQ", strategy=Recording(), contracts=load_contracts(),
        prop_rules_config=a2_prop_rules(limits_off(load_prop_rules()), CONFIG), sessions_config=load_sessions(),
        slippage_ticks=load_execution().slippage_ticks,
    )
    return {ts: o for ts, o in calls.items() if o}


def test_the_truncation_check_catches_a_planted_leak():
    risk = 17015.25 - 17005.0
    reach = {utc("2024-03-12", "09:41"): (17005.0, 17005.0, 17005.0 - 2 * risk - 1, 17005.0 - 2 * risk - 1)}
    frame = with_bars(short_reclaim_day(), reach)
    honest = _orders(frame, OvernightSweepReclaim(CONFIG, load_contracts()["MNQ"]))
    assert list(honest) == [utc("2024-03-12", "09:34")]
    cut = frame.loc[: utc("2024-03-12", "09:34")]
    # an honest strategy decides the same with or without the future ...
    assert _orders(cut, OvernightSweepReclaim(CONFIG, load_contracts()["MNQ"])) == honest
    # ... the leaky one keeps the order only while the future is there
    assert _orders(frame, LeakyReclaim(frame)).keys() == honest.keys()
    assert _orders(cut, LeakyReclaim(cut)) != _orders(frame, LeakyReclaim(frame))
