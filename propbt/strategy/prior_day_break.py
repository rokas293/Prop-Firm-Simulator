"""A5: prior-day level break and retest (EXPERIMENT_LOG.md, "A5").

  - Levels: the high and low of the previous regular session (09:30-16:00 ET, the latest earlier day the data has). No
    trade today if the contract changed between that session and today's open (data version 2 prices are not adjusted, so
    the levels would belong to another contract), or if there is no earlier session.
  - From `window_start` (09:45) to `window_end` (13:00), on 5-minute bars that start and end inside that window: a bar that
    closes above the prior-day high is the break. The first LATER bar whose low is at or below the high plus `retest_ticks`
    ticks and that closes above the high is the retest, and goes long. Once broken, a level stays broken. The mirror at
    the prior-day low: the break closes below it; the retest bar's high reaches the low minus `retest_ticks` ticks or
    above, and closes below it; short.
  - Stop: the retest bar's low (high) one `stop_ticks` beyond. Risk = |close - stop|, skipped under `min_risk_points`; a
    skipped retest uses up that side. Target `target_r` times the risk from the retest bar's close. One trade a day.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

from propbt.config import CONFIG_DIR, ContractSpec
from propbt.data.rolls import RollSchedule
from propbt.engine.events import Order, Side
from propbt.strategy.base import BarState
from propbt.strategy.five_minute import RTH_OPEN, Bar5, FiveMinuteStrategy, minutes

DEFAULT_CONFIG_PATH = CONFIG_DIR / "strategy_a5.yaml"


@dataclass(frozen=True)
class PriorDayBreakConfig:
    symbol: str = "MNQ"
    window_start: str = "09:45"
    window_end: str = "13:00"
    retest_ticks: int = 1
    target_r: float = 2.0
    stop_ticks: int = 1
    min_risk_points: float = 1.0
    flat_by: str = "15:55"
    contracts: int = 1

    def __post_init__(self) -> None:
        if self.target_r <= 0 or self.retest_ticks < 0 or self.stop_ticks < 0 or self.min_risk_points < 0 \
                or self.contracts <= 0:
            raise ValueError("target_r and contracts must be positive; the others not negative")
        if not RTH_OPEN <= minutes(self.window_start, "window_start") < minutes(self.window_end, "window_end"):
            raise ValueError("window_start must be at or after 09:30 and before window_end")
        if minutes(self.flat_by, "flat_by") < minutes(self.window_end, "window_end"):
            raise ValueError("flat_by must not be before window_end")


def load_prior_day_break_config(path: str | Path = DEFAULT_CONFIG_PATH) -> PriorDayBreakConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if raw.get("strategy") != "prior_day_break_retest":
        raise ValueError(f"{path} is not a prior_day_break_retest config")
    return PriorDayBreakConfig(
        symbol=raw["symbol"], window_start=str(raw["window_start"]), window_end=str(raw["window_end"]),
        retest_ticks=int(raw["retest_ticks"]), target_r=float(raw["target_r"]), stop_ticks=int(raw["stop_ticks"]),
        min_risk_points=float(raw["min_risk_points"]), flat_by=str(raw["flat_by"]), contracts=int(raw["contracts"]),
    )


def switch_opens(schedule: RollSchedule | None) -> tuple[pd.Timestamp, ...]:
    """When each new contract opened (UTC); empty for data without a roll schedule."""
    return () if schedule is None else tuple(s.open_at for s in schedule.switches)


class PriorDayBreakRetest(FiveMinuteStrategy):
    leg = "a5_prior_day_retest"

    def __init__(self, config: PriorDayBreakConfig, spec: ContractSpec, roll_opens: Sequence[pd.Timestamp] = ()):
        super().__init__(spec, target_r=config.target_r, stop_ticks=config.stop_ticks,
                         min_risk_points=config.min_risk_points, contracts=config.contracts)
        self.config = config
        self._roll_opens = tuple(roll_opens)
        self._start = minutes(config.window_start, "window_start")
        self._end = minutes(config.window_end, "window_end")
        self.roll_days: list[dt.date] = []      # days left out because the prior day's levels are another contract's
        self._levels: tuple[float, float] | None = None
        self._broken: set[Side] = set()
        self._used: set[Side] = set()
        self._checked = False

    def new_day(self, date: dt.date) -> None:
        self._levels, self._checked = None, False
        self._broken, self._used = set(), set()

    def _todays_levels(self, bar: Bar5, state: BarState) -> tuple[float, float] | None:
        if not self._checked:
            self._checked = True
            previous = self.previous_sessions(bar.date, 1)
            if previous:
                today_open = state.bar.ts       # a bar of today's session, later than the new contract's open
                if any(previous[0].last_ts < opened <= today_open for opened in self._roll_opens):
                    self.roll_days.append(bar.date)
                else:
                    self._levels = (previous[0].high, previous[0].low)
        return self._levels

    def on_five(self, state: BarState, bar: Bar5) -> list[Order]:
        if self.done or bar.start < self._start or bar.end > self._end:
            return []
        levels = self._todays_levels(bar, state)
        if levels is None:
            return []
        high, low = levels
        tick = self.spec.tick_size
        retest_room = self.config.retest_ticks * tick
        # a retest needs an EARLIER break, so test it before this bar can become the break
        if Side.LONG in self._broken and Side.LONG not in self._used and bar.low <= high + retest_room \
                and bar.close > high:
            self._used.add(Side.LONG)
            return self.entry(state, bar, Side.LONG, bar.low - self.stop_ticks * tick)
        if Side.SHORT in self._broken and Side.SHORT not in self._used and bar.high >= low - retest_room \
                and bar.close < low:
            self._used.add(Side.SHORT)
            return self.entry(state, bar, Side.SHORT, bar.high + self.stop_ticks * tick)
        if bar.close > high:
            self._broken.add(Side.LONG)
        if bar.close < low:
            self._broken.add(Side.SHORT)
        return []
