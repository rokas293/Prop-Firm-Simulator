"""The machinery A3, A4 and A5 share (EXPERIMENT_LOG.md, "A3", "A4", "A5"): 5-minute decisions on bar close, an entry at
the next bar's open, one trade a day, a stop and a target that are prices.

  - 5-minute bars are built from the 1-minute bars, aligned to the clock (09:30, 09:35, ...). A decision is made when a
    5-minute bar's last 1-minute bar arrives and reads nothing later. If that last 1-minute bar is missing from the
    data the bar never completes and no decision is made on it.
  - Orders are market orders with absolute stop and target levels, filled by the engine at the next bar's open; the
    target is measured from the decision bar's CLOSE (the fill price is not known at the decision), as in A2.
  - Risk = |decision close - stop|. A setup whose risk is under `min_risk_points` is skipped, and a skipped setup is
    used up like a taken one (its side, for A4 and A5; the day's direction, for A3). One trade a day: the first setup in
    time order takes the day.
  - The regular-session (09:30-16:00 ET) high and low of every earlier day are kept, for the strategies that need the
    prior days' ranges (A3's average daily range, A5's prior-day levels).
  - Flat by `flat_by`: the engine's holding rule (`flat_prop_rules`), not an order from here.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import math
from dataclasses import dataclass

import pandas as pd

from propbt.config import ContractSpec, PropRulesConfig
from propbt.engine.events import Order, OrderType, Side
from propbt.engine.restrictions import ET, parse_close_time
from propbt.strategy.base import BarState

BAR_MINUTES = 5
RTH_OPEN = 9 * 60 + 30
RTH_CLOSE = 16 * 60
KEEP_SESSIONS = 30          # earlier regular sessions kept in memory


def minutes(hhmm: str, name: str) -> int:
    value = parse_close_time(hhmm)
    if value is None:
        raise ValueError(f"{name} must be an ET 'HH:MM', not {hhmm!r}")
    return value


def flat_prop_rules(prop_rules: PropRulesConfig, flat_by: str) -> PropRulesConfig:
    """The rule set with the flat time on the engine's holding rule: the earlier of `flat_by` and the account's own
    close (which also flattens an early-close day at its last bar)."""
    close = flat_by
    if prop_rules.no_overnight and prop_rules.close_time is not None:
        close = min(close, prop_rules.close_time, key=lambda t: minutes(t, "close"))
    return dataclasses.replace(prop_rules, no_overnight=True, close_time=close)


@dataclass(frozen=True)
class Bar5:
    """A completed 5-minute bar. `start` and `end` are ET minutes of the day (end = start + 5)."""
    date: dt.date
    start: int
    open: float
    high: float
    low: float
    close: float
    volume: int

    @property
    def end(self) -> int:
        return self.start + BAR_MINUTES


@dataclass(frozen=True)
class Session:
    """One regular session (09:30-16:00 ET): its high and low, and when its first and last 1-minute bar opened."""
    date: dt.date
    high: float
    low: float
    first_ts: pd.Timestamp
    last_ts: pd.Timestamp


class FiveMinuteStrategy:
    leg = "five_minute"

    def __init__(self, spec: ContractSpec, *, target_r: float, stop_ticks: int, min_risk_points: float, contracts: int):
        self.spec = spec
        self.stop_ticks = stop_ticks
        self._target_r, self._min_risk, self._contracts = target_r, min_risk_points, contracts
        self._sessions: dict[dt.date, Session] = {}
        self._date: dt.date | None = None
        self._bucket: tuple[pd.Timestamp, float, float, float, float, int] | None = None   # key, o, h, l, c, volume
        self.done = False                                   # today's trade is taken or forfeited
        self.skipped: list[tuple[dt.date, str]] = []        # setups skipped for too little risk or reward

    # -- what a strategy fills in ------------------------------------------------------------------------------
    def new_day(self, date: dt.date) -> None:
        """Called on the first bar of each ET calendar date, before anything else on it."""

    def on_five(self, state: BarState, bar: Bar5) -> list[Order]:
        """Called on every completed 5-minute bar, overnight included, in time order."""
        raise NotImplementedError

    # -- helpers for the strategies ----------------------------------------------------------------------------
    def previous_sessions(self, date: dt.date, count: int | None = None) -> list[Session]:
        """The regular sessions before `date`, oldest first; the last `count` of them if given."""
        before = [s for d, s in sorted(self._sessions.items()) if d < date]
        return before if count is None else before[-count:]

    def entry(self, state: BarState, bar: Bar5, side: Side, stop: float, target_distance: float | None = None,
              min_reward_r: float | None = None) -> list[Order]:
        """The order for a setup that fired on `bar`, or [] if it is skipped (then the day is still open, and the
        strategy itself marks the setup used up). `target_distance`: from the close, in points (default `target_r` times the risk); skipped if it is under
        `min_reward_r` times the risk. The target is rounded to the farther tick, as for A1 and A2."""
        risk = abs(bar.close - stop)
        if risk < self._min_risk or risk <= 0:
            self.skipped.append((bar.date, "risk"))
            return []
        distance = self._target_r * risk if target_distance is None else target_distance
        if min_reward_r is not None and distance < min_reward_r * risk:
            self.skipped.append((bar.date, "reward"))
            return []
        if state.symbol in state.open_positions:
            return []
        ticks = math.ceil(distance / self.spec.tick_size - 1e-9)
        self.done = True
        return [Order(
            ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.MARKET, contracts=self._contracts,
            sl_price=stop, tp_price=bar.close + side.sign * ticks * self.spec.tick_size, reason=self.leg,
        )]

    # -- the driver --------------------------------------------------------------------------------------------
    def on_bar(self, state: BarState) -> list[Order]:
        bar = state.bar
        local = bar.ts.tz_convert(ET)
        minute = local.hour * 60 + local.minute
        date = local.date()
        if date != self._date:
            self._date, self.done = date, False
            for stale in sorted(self._sessions)[:-KEEP_SESSIONS]:
                del self._sessions[stale]
            self.new_day(date)
        if RTH_OPEN <= minute < RTH_CLOSE:
            old = self._sessions.get(date)
            self._sessions[date] = (
                Session(date, bar.high, bar.low, bar.ts, bar.ts) if old is None
                else Session(date, max(old.high, bar.high), min(old.low, bar.low), old.first_ts, bar.ts))

        start = minute - minute % BAR_MINUTES
        key = bar.ts.floor(f"{BAR_MINUTES}min")
        if self._bucket is None or self._bucket[0] != key:
            self._bucket = (key, bar.open, bar.high, bar.low, bar.close, bar.volume)
        else:
            _, first, high, low, _, volume = self._bucket
            self._bucket = (key, first, max(high, bar.high), min(low, bar.low), bar.close, volume + bar.volume)
        if minute != start + BAR_MINUTES - 1:
            return []                       # the 5-minute bar is not complete
        _, first, high, low, close, volume = self._bucket
        self._bucket = None
        return self.on_five(state, Bar5(date, start, first, high, low, close, volume))
