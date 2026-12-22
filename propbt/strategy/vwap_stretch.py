"""A4: VWAP stretch reversion (EXPERIMENT_LOG.md, "A4").

  - Session VWAP and the volume-weighted standard deviation, from the 09:30 ET bar, on 5-minute bars with the typical price
    (high + low + close) / 3 as the price and the bar's volume as the weight: vwap = sum(p v) / sum(v),
    sigma = sqrt(max(sum(p^2 v) / sum(v) - vwap^2, 0)) (population, not sample). Each bar's values include that bar.
  - From `window_start` (10:00) to `window_end` (15:00), on bars that start and end inside that window: a bar that
    closes above vwap + `band_sigmas` x sigma starts an upper excursion; the first later bar that closes at or below
    that band ends it, and shorts. Lower side: the mirror, long. Only the first excursion per side is considered,
    taken or skipped.
  - Stop: the highest high (lowest low) from the excursion's first bar through the ending bar, one `stop_ticks` beyond.
    Risk = |close - stop|, skipped under `min_risk_points`.
  - Target: the fixed level vwap at the ending bar's close, at the farther tick from that close. The setup is skipped if
    it is less than `min_reward_r` times the risk away, or on the wrong side of the close. One trade a day.
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from pathlib import Path

import yaml

from propbt.config import CONFIG_DIR, ContractSpec
from propbt.engine.events import Order, Side
from propbt.strategy.base import BarState
from propbt.strategy.five_minute import (
    RTH_CLOSE,
    RTH_OPEN,
    Bar5,
    FiveMinuteStrategy,
    minutes,
)

DEFAULT_CONFIG_PATH = CONFIG_DIR / "strategy_a4.yaml"


@dataclass(frozen=True)
class VwapStretchConfig:
    symbol: str = "MNQ"
    window_start: str = "10:00"
    window_end: str = "15:00"
    band_sigmas: float = 2.0
    min_reward_r: float = 1.0
    stop_ticks: int = 1
    min_risk_points: float = 1.0
    flat_by: str = "15:55"
    contracts: int = 1

    def __post_init__(self) -> None:
        if self.band_sigmas <= 0 or self.min_reward_r < 0 or self.stop_ticks < 0 or self.min_risk_points < 0 \
                or self.contracts <= 0:
            raise ValueError("band_sigmas and contracts must be positive; the others not negative")
        if not RTH_OPEN <= minutes(self.window_start, "window_start") < minutes(self.window_end, "window_end"):
            raise ValueError("window_start must be at or after 09:30 and before window_end")
        if minutes(self.flat_by, "flat_by") < minutes(self.window_end, "window_end"):
            raise ValueError("flat_by must not be before window_end")


def load_vwap_stretch_config(path: str | Path = DEFAULT_CONFIG_PATH) -> VwapStretchConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if raw.get("strategy") != "vwap_stretch_reversion":
        raise ValueError(f"{path} is not a vwap_stretch_reversion config")
    return VwapStretchConfig(
        symbol=raw["symbol"], window_start=str(raw["window_start"]), window_end=str(raw["window_end"]),
        band_sigmas=float(raw["band_sigmas"]), min_reward_r=float(raw["min_reward_r"]),
        stop_ticks=int(raw["stop_ticks"]), min_risk_points=float(raw["min_risk_points"]), flat_by=str(raw["flat_by"]),
        contracts=int(raw["contracts"]),
    )


class VwapStretchReversion(FiveMinuteStrategy):
    leg = "a4_vwap_stretch"

    def __init__(self, config: VwapStretchConfig, spec: ContractSpec):
        # no target_r: the target is the VWAP level
        super().__init__(spec, target_r=1.0, stop_ticks=config.stop_ticks, min_risk_points=config.min_risk_points,
                         contracts=config.contracts)
        self.config = config
        self._start = minutes(config.window_start, "window_start")
        self._end = minutes(config.window_end, "window_end")
        self.excursions = {Side.SHORT: 0, Side.LONG: 0}     # excursions that ended inside the window, for the report

    def new_day(self, date: dt.date) -> None:
        self._volume = self._pv = self._p2v = 0.0
        self._extreme: dict[Side, float | None] = {Side.SHORT: None, Side.LONG: None}   # the open excursion's extreme
        self._used: set[Side] = set()

    def on_five(self, state: BarState, bar: Bar5) -> list[Order]:
        if not RTH_OPEN <= bar.start < RTH_CLOSE:
            return []
        price = (bar.high + bar.low + bar.close) / 3.0
        self._volume += bar.volume
        self._pv += price * bar.volume
        self._p2v += price * price * bar.volume
        if bar.start < self._start or bar.end > self._end or self._volume <= 0:
            return []
        vwap = self._pv / self._volume
        sigma = math.sqrt(max(self._p2v / self._volume - vwap * vwap, 0.0))
        if sigma <= 0:
            return []
        band = self.config.band_sigmas * sigma
        tick = self.spec.tick_size
        for side, beyond, inside in (
            (Side.SHORT, bar.close > vwap + band, bar.close <= vwap + band),
            (Side.LONG, bar.close < vwap - band, bar.close >= vwap - band),
        ):
            if side in self._used:
                continue
            extreme = self._extreme[side]
            if extreme is None and not beyond:
                continue                     # no open excursion, and this bar does not start one
            reach = bar.high if side is Side.SHORT else bar.low
            self._extreme[side] = reach if extreme is None else (
                max(extreme, reach) if side is Side.SHORT else min(extreme, reach))
            if not inside:
                continue
            # the first bar back inside the band: this excursion is over, and the side is used up
            self._used.add(side)
            self.excursions[side] += 1
            if self.done:
                continue
            stop = self._extreme[side] - side.sign * self.stop_ticks * tick   # type: ignore[operator]
            distance = side.sign * (vwap - bar.close)
            if distance <= 0:
                self.skipped.append((bar.date, "target on the wrong side"))
                return []
            return self.entry(state, bar, side, stop, target_distance=distance, min_reward_r=self.config.min_reward_r)
        return []
