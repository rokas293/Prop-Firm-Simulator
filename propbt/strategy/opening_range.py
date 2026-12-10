"""A1: the New York opening-range breakout (EXPERIMENT_LOG.md, "A1").

  - The range is the high and low of the bars from 09:30 ET to 09:30 + `or_minutes`.
  - From then until `window_end` a buy stop rests at the high and a sell stop at the low, one
    cancelling the other. The first bar to reach either edge ends the day's chances.
  - Stop = the other edge. Target = the broken edge plus `target_r` ranges. Both are price levels
    set from the range, so a fill at a worse price changes the realised risk, not the levels.
  - Flat by `flat_by`: not an order from here but the engine's holding rule (`a1_prop_rules`).

An engine order lives for one bar, so "resting" means: submitted again at each bar's close, for the
next bar. No look-ahead: the range is complete before the first order, and each decision reads only
the bar it is made on.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import math
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

from propbt.config import CONFIG_DIR, ContractSpec, PropRulesConfig
from propbt.engine.events import Order, OrderType, Side
from propbt.engine.restrictions import ET, parse_close_time
from propbt.strategy.base import BarState

LEG = "a1_orb"
RANGE_OPEN_MINUTE = 9 * 60 + 30
N_FREE_PARAMETERS = 4   # or_minutes, window_end, target_r, size
DEFAULT_CONFIG_PATH = CONFIG_DIR / "strategy_a1.yaml"


def _minutes(hhmm: str, name: str) -> int:
    value = parse_close_time(hhmm)
    if value is None:
        raise ValueError(f"{name} must be an ET 'HH:MM', not {hhmm!r}")
    return value


@dataclass(frozen=True)
class OpeningRangeConfig:
    symbol: str = "MNQ"
    start: str = "2021-07-16"
    end: str = "2024-10-13"
    or_minutes: int = 15
    window_end: str = "11:30"
    target_r: float = 2.0
    contracts: int | None = 1
    risk_dollars: float | None = None
    max_contracts: int = 50
    flat_by: str = "15:55"
    window_start: str | None = None   # None = when the range closes

    def __post_init__(self) -> None:
        if self.or_minutes <= 0:
            raise ValueError("or_minutes must be positive")
        if self.target_r <= 0:
            raise ValueError("target_r must be positive")
        if (self.contracts is None) == (self.risk_dollars is None):
            raise ValueError("give exactly one of contracts and risk_dollars")
        if self.contracts is not None and self.contracts <= 0:
            raise ValueError("contracts must be positive")
        if self.risk_dollars is not None and self.risk_dollars <= 0:
            raise ValueError("risk_dollars must be positive")
        if self.window_start_minute < self.range_end_minute:
            raise ValueError("window_start cannot be before the range has closed")
        if _minutes(self.window_end, "window_end") <= self.window_start_minute:
            raise ValueError("window_end must be after the window opens")
        if _minutes(self.flat_by, "flat_by") < _minutes(self.window_end, "window_end"):
            raise ValueError("flat_by must not be before window_end")

    @property
    def range_end_minute(self) -> int:
        return RANGE_OPEN_MINUTE + self.or_minutes

    @property
    def window_start_minute(self) -> int:
        if self.window_start is None:
            return self.range_end_minute
        return _minutes(self.window_start, "window_start")


def load_opening_range_config(path: str | Path = DEFAULT_CONFIG_PATH) -> OpeningRangeConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if raw.get("strategy") != "opening_range_breakout":
        raise ValueError(f"{path} is not an opening_range_breakout config")
    sizing = raw["sizing"]
    contracts, risk = sizing.get("contracts"), sizing.get("risk_dollars")
    return OpeningRangeConfig(
        symbol=raw["symbol"], start=str(raw["run"]["start"]), end=str(raw["run"]["end"]),
        or_minutes=int(raw["or_minutes"]), window_end=str(raw["window_end"]),
        target_r=float(raw["target_r"]),
        contracts=None if contracts is None else int(contracts),
        risk_dollars=None if risk is None else float(risk),
        max_contracts=int(sizing.get("max_contracts", 50)),
        flat_by=str(raw["flat_by"]), window_start=raw.get("window_start"),
    )


def a1_prop_rules(prop_rules: PropRulesConfig, config: OpeningRangeConfig) -> PropRulesConfig:
    """The rule set with A1's flat time on the engine's holding rule: the earlier of `flat_by` and the
    account's own close. That rule also flattens an early-close day at its last bar."""
    close = config.flat_by
    if prop_rules.no_overnight and prop_rules.close_time is not None:
        close = min(close, prop_rules.close_time, key=lambda t: _minutes(t, "close"))
    return dataclasses.replace(prop_rules, no_overnight=True, close_time=close)


class OpeningRangeBreakout:
    def __init__(self, config: OpeningRangeConfig, spec: ContractSpec):
        self.config = config
        self.spec = spec
        self._window_end_minute = _minutes(config.window_end, "window_end")
        self._new_day(None)

    def _new_day(self, day: dt.date | None) -> None:
        self._day = day
        self.high: float | None = None
        self.low: float | None = None
        self._broken = False     # an edge was reached while orders were resting
        self._resting = False    # orders were submitted for the bar now being seen

    def _size(self) -> int:
        cfg = self.config
        if cfg.contracts is not None:
            return cfg.contracts
        per_contract = (self.high - self.low) * self.spec.point_value
        return min(cfg.max_contracts, math.floor(cfg.risk_dollars / per_contract))

    def _target(self, side: Side, edge: float) -> float:
        """`target_r` ranges beyond the edge, on the tick grid; between ticks, the farther one."""
        ticks = self.config.target_r * (self.high - self.low) / self.spec.tick_size
        return edge + side.sign * math.ceil(ticks - 1e-9) * self.spec.tick_size

    def on_bar(self, state: BarState) -> list[Order]:
        cfg, bar = self.config, state.bar
        local = bar.ts.tz_convert(ET)
        if local.date() != self._day:
            self._new_day(local.date())
        minute = local.hour * 60 + local.minute

        if self._resting and (bar.high >= self.high or bar.low <= self.low):
            self._broken = True
        self._resting = False

        if RANGE_OPEN_MINUTE <= minute < cfg.range_end_minute:
            self.high = bar.high if self.high is None else max(self.high, bar.high)
            self.low = bar.low if self.low is None else min(self.low, bar.low)

        next_minute = minute + 1
        if not cfg.window_start_minute <= next_minute < self._window_end_minute:
            return []
        if self._broken or self.high is None or self.high <= self.low or state.symbol in state.open_positions:
            return []
        contracts = self._size()
        if contracts <= 0:
            return []

        end = self._window_end_minute
        expire = pd.Timestamp(
            year=local.year, month=local.month, day=local.day, hour=end // 60, minute=end % 60, tz=ET,
        ).tz_convert("UTC")
        group = f"{LEG}:{self._day.isoformat()}"
        self._resting = True
        return [
            Order(ts=bar.ts, symbol=state.symbol, side=side, order_type=OrderType.STOP, contracts=contracts,
                  limit_price=edge, sl_price=stop, tp_price=self._target(side, edge),
                  oco_group=group, expire_ts=expire, reason=f"{LEG}:ny")
            for side, edge, stop in ((Side.LONG, self.high, self.low), (Side.SHORT, self.low, self.high))
        ]
