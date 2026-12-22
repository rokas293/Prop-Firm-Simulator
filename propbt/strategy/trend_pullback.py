"""A3: trend-day pullback (EXPERIMENT_LOG.md, "A3").

  - At `trend_time` (10:30 ET) the move is the close of the 5-minute bar ending then, minus the open of the 09:30 bar. If
    |move| >= `move_adr_fraction` times the average daily range of the previous `adr_sessions` completed regular
    sessions (09:30-16:00 ET high minus low), the day's direction is the sign of the move; otherwise there is no trade.
  - From `trend_time` to `window_end` (14:00), on 5-minute bars that end by then: with the trend up, the first bar whose
    low is at or below the `ema_bars`-bar EMA and that closes above it takes a long (mirror for a downtrend).
  - The EMA runs over every 5-minute close the data has, overnight included, with the usual 2 / (n + 1) weight, seeded
    with the first close; its value at a bar includes that bar's own close. It is not used before `ema_bars` bars.
  - Stop: that bar's low (high) one `stop_ticks` beyond. Risk = |close - stop|, skipped under `min_risk_points`. Target
    `target_r` times the risk from the bar's close. One trade a day.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import yaml

from propbt.config import CONFIG_DIR, ContractSpec
from propbt.engine.events import Order, Side
from propbt.strategy.base import BarState
from propbt.strategy.five_minute import RTH_OPEN, Bar5, FiveMinuteStrategy, minutes

DEFAULT_CONFIG_PATH = CONFIG_DIR / "strategy_a3.yaml"


@dataclass(frozen=True)
class TrendPullbackConfig:
    symbol: str = "MNQ"
    trend_time: str = "10:30"
    window_end: str = "14:00"
    move_adr_fraction: float = 0.5
    adr_sessions: int = 14
    ema_bars: int = 20
    target_r: float = 2.0
    stop_ticks: int = 1
    min_risk_points: float = 1.0
    flat_by: str = "15:55"
    contracts: int = 1

    def __post_init__(self) -> None:
        if self.target_r <= 0 or self.stop_ticks < 0 or self.min_risk_points < 0 or self.contracts <= 0:
            raise ValueError("target_r and contracts must be positive; stop_ticks and min_risk_points not negative")
        if self.move_adr_fraction <= 0 or self.adr_sessions <= 0 or self.ema_bars <= 0:
            raise ValueError("move_adr_fraction, adr_sessions and ema_bars must be positive")
        if not RTH_OPEN < minutes(self.trend_time, "trend_time") < minutes(self.window_end, "window_end"):
            raise ValueError("trend_time must be after 09:30 and before window_end")
        if minutes(self.flat_by, "flat_by") < minutes(self.window_end, "window_end"):
            raise ValueError("flat_by must not be before window_end")


def load_trend_pullback_config(path: str | Path = DEFAULT_CONFIG_PATH) -> TrendPullbackConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if raw.get("strategy") != "trend_day_pullback":
        raise ValueError(f"{path} is not a trend_day_pullback config")
    return TrendPullbackConfig(
        symbol=raw["symbol"], trend_time=str(raw["trend_time"]), window_end=str(raw["window_end"]),
        move_adr_fraction=float(raw["move_adr_fraction"]), adr_sessions=int(raw["adr_sessions"]),
        ema_bars=int(raw["ema_bars"]), target_r=float(raw["target_r"]), stop_ticks=int(raw["stop_ticks"]),
        min_risk_points=float(raw["min_risk_points"]), flat_by=str(raw["flat_by"]), contracts=int(raw["contracts"]),
    )


class TrendDayPullback(FiveMinuteStrategy):
    leg = "a3_trend_pullback"

    def __init__(self, config: TrendPullbackConfig, spec: ContractSpec):
        super().__init__(spec, target_r=config.target_r, stop_ticks=config.stop_ticks,
                         min_risk_points=config.min_risk_points, contracts=config.contracts)
        self.config = config
        self._trend_end = minutes(config.trend_time, "trend_time")
        self._window_end = minutes(config.window_end, "window_end")
        self._ema: float | None = None
        self._ema_count = 0
        self._open: float | None = None
        self._direction: Side | None = None
        self.trend_days = {Side.LONG: 0, Side.SHORT: 0}     # days with a trend, by direction, for the report

    def new_day(self, date: dt.date) -> None:
        self._open, self._direction = None, None

    def _update_ema(self, close: float) -> float:
        alpha = 2.0 / (self.config.ema_bars + 1)
        self._ema = close if self._ema is None else self._ema + alpha * (close - self._ema)
        self._ema_count += 1
        return self._ema

    def on_five(self, state: BarState, bar: Bar5) -> list[Order]:
        ema = self._update_ema(bar.close)
        if bar.start == RTH_OPEN:
            self._open = bar.open
        if bar.end == self._trend_end:
            self._decide_direction(bar)
            return []
        if self._direction is None or self.done or bar.start < self._trend_end or bar.end > self._window_end:
            return []
        if self._ema_count < self.config.ema_bars:
            return []
        tick = self.spec.tick_size
        side = self._direction
        if side is Side.LONG and bar.low <= ema and bar.close > ema:
            stop = bar.low - self.stop_ticks * tick
        elif side is Side.SHORT and bar.high >= ema and bar.close < ema:
            stop = bar.high + self.stop_ticks * tick
        else:
            return []
        self._direction = None               # the first pullback is the only one considered, taken or skipped
        return self.entry(state, bar, side, stop)

    def _decide_direction(self, bar: Bar5) -> None:
        if self._open is None:
            return
        previous = self.previous_sessions(bar.date, self.config.adr_sessions)
        if len(previous) < self.config.adr_sessions:
            return
        adr = sum(s.high - s.low for s in previous) / len(previous)
        move = bar.close - self._open
        if abs(move) >= self.config.move_adr_fraction * adr and move != 0:
            self._direction = Side.LONG if move > 0 else Side.SHORT
            self.trend_days[self._direction] += 1
