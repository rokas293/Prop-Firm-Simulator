"""A2: overnight high/low sweep and reclaim (EXPERIMENT_LOG.md, "A2" and "A2 native port").

  - Overnight range: the high and low of the 1-minute bars from 18:00 ET on the previous calendar day to 09:30 ET.
  - From 09:30, on completed 5-minute bars (built here from the 1-minute bars):
      short: a bar whose high is above the overnight high is the sweep; the first bar (that one or a later one) that
             closes back below it is the reclaim. Long: the mirror at the overnight low.
  - The reclaim bar must end by `window_end` (11:00). Only the first reclaim per side is considered, taken or not.
  - Entry: a market order, filled at the next bar's open. Stop: the sweep's extreme (from its first bar through the
    reclaim bar inclusive) one `stop_ticks` beyond. Risk = |reclaim close - stop|; skipped under `min_risk_points`.
    Target = `target_r` times that risk from the reclaim CLOSE (the screen measured from the close, not the fill).
  - One trade a day: the first reclaim in time order takes the day; a bar that reclaims both sides takes neither.
  - Flat by `flat_by`: the engine's holding rule (`a2_prop_rules`), not an order from here.

A decision is made only when a 5-minute bar's last 1-minute bar arrives, and reads nothing later. If that last
1-minute bar is missing from the data, the bar never completes and no decision is made on it.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import math
from dataclasses import dataclass
from pathlib import Path

import yaml

from propbt.config import CONFIG_DIR, ContractSpec, PropRulesConfig
from propbt.engine.events import Order, OrderType, Side
from propbt.engine.restrictions import ET, parse_close_time
from propbt.strategy.base import BarState

LEG = "a2_sweep"
OPEN_MINUTE = 9 * 60 + 30
OVERNIGHT_START_MINUTE = 18 * 60
BAR_MINUTES = 5
DEFAULT_CONFIG_PATH = CONFIG_DIR / "strategy_a2.yaml"


def _minutes(hhmm: str, name: str) -> int:
    value = parse_close_time(hhmm)
    if value is None:
        raise ValueError(f"{name} must be an ET 'HH:MM', not {hhmm!r}")
    return value


@dataclass(frozen=True)
class OvernightSweepConfig:
    symbol: str = "MNQ"
    window_end: str = "11:00"      # the reclaim bar must end by this time
    target_r: float = 2.0
    stop_ticks: int = 1
    min_risk_points: float = 1.0
    flat_by: str = "15:55"
    contracts: int = 1

    def __post_init__(self) -> None:
        if self.target_r <= 0 or self.stop_ticks < 0 or self.min_risk_points < 0 or self.contracts <= 0:
            raise ValueError("target_r and contracts must be positive; stop_ticks and min_risk_points not negative")
        if _minutes(self.window_end, "window_end") <= OPEN_MINUTE + BAR_MINUTES - 1:
            raise ValueError("window_end must leave room for one 5-minute bar after 09:30")
        if _minutes(self.flat_by, "flat_by") < _minutes(self.window_end, "window_end"):
            raise ValueError("flat_by must not be before window_end")


def load_overnight_sweep_config(path: str | Path = DEFAULT_CONFIG_PATH) -> OvernightSweepConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if raw.get("strategy") != "overnight_sweep_reclaim":
        raise ValueError(f"{path} is not an overnight_sweep_reclaim config")
    return OvernightSweepConfig(
        symbol=raw["symbol"], window_end=str(raw["window_end"]), target_r=float(raw["target_r"]),
        stop_ticks=int(raw["stop_ticks"]), min_risk_points=float(raw["min_risk_points"]), flat_by=str(raw["flat_by"]),
        contracts=int(raw["contracts"]),
    )


def a2_prop_rules(prop_rules: PropRulesConfig, config: OvernightSweepConfig) -> PropRulesConfig:
    """The rule set with A2's flat time on the engine's holding rule: the earlier of `flat_by` and the account's
    own close (which also flattens an early-close day at its last bar)."""
    close = config.flat_by
    if prop_rules.no_overnight and prop_rules.close_time is not None:
        close = min(close, prop_rules.close_time, key=lambda t: _minutes(t, "close"))
    return dataclasses.replace(prop_rules, no_overnight=True, close_time=close)


class OvernightSweepReclaim:
    def __init__(self, config: OvernightSweepConfig, spec: ContractSpec):
        self.config = config
        self.spec = spec
        self._window_end_minute = _minutes(config.window_end, "window_end")
        self.double_reclaim_days: list[dt.date] = []      # days a single bar reclaimed both sides (no trade)
        self._overnight: dict[dt.date, tuple[float, float]] = {}
        self._new_day(None)

    def _new_day(self, day: dt.date | None) -> None:
        self._day = day
        self._range: tuple[float, float] | None = None
        self._swept: dict[Side, float | None] = {Side.SHORT: None, Side.LONG: None}   # the sweep's extreme so far
        self._considered: set[Side] = set()
        self._done = False
        self._bucket: tuple[int, float, float] | None = None    # (start minute, high, low) of the open 5-minute bar

    def _accumulate_overnight(self, key: dt.date, high: float, low: float) -> None:
        old = self._overnight.get(key)
        self._overnight[key] = (high, low) if old is None else (max(old[0], high), min(old[1], low))
        for stale in [d for d in self._overnight if d < key - dt.timedelta(days=4)]:
            del self._overnight[stale]

    def _target(self, side: Side, close: float, risk: float) -> float:
        ticks = self.config.target_r * risk / self.spec.tick_size
        return close + side.sign * math.ceil(ticks - 1e-9) * self.spec.tick_size

    def on_bar(self, state: BarState) -> list[Order]:
        bar = state.bar
        local = bar.ts.tz_convert(ET)
        minute = local.hour * 60 + local.minute

        # The overnight session belongs to the date it ends on: 18:00 onward counts for the next calendar day.
        if minute >= OVERNIGHT_START_MINUTE or minute < OPEN_MINUTE:
            key = local.date() + dt.timedelta(days=1) if minute >= OVERNIGHT_START_MINUTE else local.date()
            self._accumulate_overnight(key, bar.high, bar.low)
            return []

        if local.date() != self._day:
            self._new_day(local.date())
            self._range = self._overnight.get(local.date())
        if self._range is None or self._range[0] <= self._range[1] or minute >= self._window_end_minute:
            return []

        start = minute - (minute - OPEN_MINUTE) % BAR_MINUTES
        if self._bucket is None or self._bucket[0] != start:
            self._bucket = (start, bar.high, bar.low)
        else:
            self._bucket = (start, max(self._bucket[1], bar.high), min(self._bucket[2], bar.low))
        if minute != start + BAR_MINUTES - 1:
            return []                       # the 5-minute bar is not complete
        _, high, low = self._bucket
        close = bar.close
        overnight_high, overnight_low = self._range
        return self._decide(state, high, low, close, start + BAR_MINUTES, overnight_high, overnight_low)

    def _decide(self, state: BarState, high: float, low: float, close: float, end: int,
                overnight_high: float, overnight_low: float) -> list[Order]:
        cfg = self.config
        reclaimed: list[Side] = []
        for side, swept_now, back_inside in (
            (Side.SHORT, high > overnight_high, close < overnight_high),
            (Side.LONG, low < overnight_low, close > overnight_low),
        ):
            if side in self._considered:
                continue
            if swept_now:
                extreme = self._swept[side]
                self._swept[side] = (max(extreme, high) if side is Side.SHORT else min(extreme, low)) \
                    if extreme is not None else (high if side is Side.SHORT else low)
            if self._swept[side] is not None and back_inside:
                reclaimed.append(side)
        if self._done or not reclaimed or end > self._window_end_minute:
            return []
        for side in reclaimed:
            self._considered.add(side)
        if len(reclaimed) == 2:
            self.double_reclaim_days.append(state.bar.ts.tz_convert(ET).date())
            self._done = True
            return []
        side = reclaimed[0]
        extreme = self._swept[side]
        assert extreme is not None
        stop = extreme - side.sign * cfg.stop_ticks * self.spec.tick_size
        risk = abs(close - stop)
        if risk < cfg.min_risk_points or state.symbol in state.open_positions:
            return []
        self._done = True
        return [Order(
            ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.MARKET, contracts=cfg.contracts,
            sl_price=stop, tp_price=self._target(side, close, risk), reason=f"{LEG}:ny",
        )]
