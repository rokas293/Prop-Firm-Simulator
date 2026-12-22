"""The strategies the screen can run: one class per native strategy, no Eval Lab weld.

This is deliberately not `eval_lab/strategies.py`: that file is hashed into every parity certificate and every
recorded signal (`store.RECORD_FILES`), so adding a strategy there would invalidate all of them. A screen strategy
only has to say how to produce its trades at 1 contract; an idea that survives and is chained into the Eval Lab
gets an `EvalStrategy` there as a separate, logged step (see chain.py).
"""
from __future__ import annotations

import dataclasses
from abc import ABC, abstractmethod
from typing import Any

import pandas as pd

from propbt.config import load_contracts, load_prop_rules
from propbt.data import versions
from propbt.eval_lab import store
from propbt.eval_lab.grid import canonical
from propbt.reporting.metrics import Trade
from propbt.research.a1 import limits_off, run_a1
from propbt.research.a2 import run_a2
from propbt.research.five_minute import run_five_minute
from propbt.strategy.opening_range import load_opening_range_config
from propbt.strategy.overnight_sweep import load_overnight_sweep_config
from propbt.strategy.prior_day_break import (
    PriorDayBreakRetest,
    load_prior_day_break_config,
    switch_opens,
)
from propbt.strategy.trend_pullback import TrendDayPullback, load_trend_pullback_config
from propbt.strategy.vwap_stretch import VwapStretchReversion, load_vwap_stretch_config


class ScreenStrategy(ABC):
    id: str
    code_files: tuple[str, ...]      # relative to propbt/; what the logged params_hash covers

    @abstractmethod
    def params(self) -> dict[str, Any]:
        """Everything that fixes this variant of the strategy (the instrument is not part of it)."""

    @abstractmethod
    def trades(self, bars: pd.DataFrame, instrument: str, data_version: int) -> list[Trade]:
        """Every trade over `bars` at 1 contract, with the account's loss limits and target off (not a Combine),
        costs as the engine charges them. `bars` are in-sample 1-minute bars."""

    def params_hash(self) -> str:
        return store.files_hash(self.code_files, extra=canonical(self.params()))


class A1Screen(ScreenStrategy):
    """The New York 15-minute opening-range breakout, as logged (09:45, 11:30, flat 15:55), 2R."""

    id = "a1"
    code_files = ("strategy/opening_range.py", "strategy/base.py", "research/a1.py", "config/strategy_a1.yaml")

    def params(self) -> dict[str, Any]:
        config = dataclasses.asdict(load_opening_range_config())
        for name in ("symbol", "start", "end"):
            config.pop(name)
        return config

    def trades(self, bars: pd.DataFrame, instrument: str, data_version: int) -> list[Trade]:
        config = dataclasses.replace(load_opening_range_config(), symbol=instrument, contracts=1, risk_dollars=None)
        run = run_a1(bars, config, limits_off(load_prop_rules()),
                     roll_schedule=versions.roll_schedule(instrument, data_version))
        return run.trades


class A2Screen(ScreenStrategy):
    """The overnight high/low sweep and reclaim, as logged in "A2 native port": 5-minute decisions, 2R from the
    reclaim close, flat 15:55. A cross-check of the screen against TradingView's; A2 stays killed."""

    id = "a2"
    code_files = ("strategy/overnight_sweep.py", "strategy/base.py", "research/a2.py", "config/strategy_a2.yaml")

    def params(self) -> dict[str, Any]:
        config = dataclasses.asdict(load_overnight_sweep_config())
        config.pop("symbol")
        return config

    def trades(self, bars: pd.DataFrame, instrument: str, data_version: int) -> list[Trade]:
        config = dataclasses.replace(load_overnight_sweep_config(), symbol=instrument, contracts=1)
        run = run_a2(bars, config, limits_off(load_prop_rules()),
                     roll_schedule=versions.roll_schedule(instrument, data_version))
        return run.trades


FIVE_MINUTE_FILES = ("strategy/five_minute.py", "strategy/base.py", "research/five_minute.py")


class A3Screen(ScreenStrategy):
    """Trend-day pullback, as logged under "A3": the 09:30 to 10:30 move against half the 14-session average range,
    then the first 5-minute pullback to the 20-bar EMA, 2R, flat 15:55."""

    id = "a3"
    code_files = (*FIVE_MINUTE_FILES, "strategy/trend_pullback.py", "config/strategy_a3.yaml")

    def params(self) -> dict[str, Any]:
        config = dataclasses.asdict(load_trend_pullback_config())
        config.pop("symbol")
        return config

    def trades(self, bars: pd.DataFrame, instrument: str, data_version: int) -> list[Trade]:
        config = dataclasses.replace(load_trend_pullback_config(), symbol=instrument, contracts=1)
        strategy = TrendDayPullback(config, load_contracts()[instrument])
        return run_five_minute(bars, instrument, strategy, config.flat_by, limits_off(load_prop_rules()),
                               versions.roll_schedule(instrument, data_version)).trades


class A4Screen(ScreenStrategy):
    """VWAP stretch reversion, as logged under "A4": the first bar back inside the 2-sigma band, faded to VWAP."""

    id = "a4"
    code_files = (*FIVE_MINUTE_FILES, "strategy/vwap_stretch.py", "config/strategy_a4.yaml")

    def params(self) -> dict[str, Any]:
        config = dataclasses.asdict(load_vwap_stretch_config())
        config.pop("symbol")
        return config

    def trades(self, bars: pd.DataFrame, instrument: str, data_version: int) -> list[Trade]:
        config = dataclasses.replace(load_vwap_stretch_config(), symbol=instrument, contracts=1)
        strategy = VwapStretchReversion(config, load_contracts()[instrument])
        return run_five_minute(bars, instrument, strategy, config.flat_by, limits_off(load_prop_rules()),
                               versions.roll_schedule(instrument, data_version)).trades


class A5Screen(ScreenStrategy):
    """Prior-day level break and retest, as logged under "A5": the first retest after a close beyond the level, 2R."""

    id = "a5"
    code_files = (*FIVE_MINUTE_FILES, "strategy/prior_day_break.py", "data/rolls.py", "config/strategy_a5.yaml")

    def params(self) -> dict[str, Any]:
        config = dataclasses.asdict(load_prior_day_break_config())
        config.pop("symbol")
        return config

    def trades(self, bars: pd.DataFrame, instrument: str, data_version: int) -> list[Trade]:
        config = dataclasses.replace(load_prior_day_break_config(), symbol=instrument, contracts=1)
        schedule = versions.roll_schedule(instrument, data_version)
        strategy = PriorDayBreakRetest(config, load_contracts()[instrument], switch_opens(schedule))
        return run_five_minute(bars, instrument, strategy, config.flat_by, limits_off(load_prop_rules()),
                               schedule).trades


REGISTRY: dict[str, type[ScreenStrategy]] = {
    "a1": A1Screen, "a2": A2Screen, "a3": A3Screen, "a4": A4Screen, "a5": A5Screen,
}


def get(strategy_id: str) -> ScreenStrategy:
    if strategy_id not in REGISTRY:
        raise KeyError(f"no screen strategy {strategy_id!r}; known: {sorted(REGISTRY)}")
    return REGISTRY[strategy_id]()
