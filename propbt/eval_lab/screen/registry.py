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

from propbt.config import load_prop_rules
from propbt.data import versions
from propbt.eval_lab import store
from propbt.eval_lab.grid import canonical
from propbt.reporting.metrics import Trade
from propbt.research.a1 import limits_off, run_a1
from propbt.strategy.opening_range import load_opening_range_config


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


REGISTRY: dict[str, type[ScreenStrategy]] = {"a1": A1Screen}


def get(strategy_id: str) -> ScreenStrategy:
    if strategy_id not in REGISTRY:
        raise KeyError(f"no screen strategy {strategy_id!r}; known: {sorted(REGISTRY)}")
    return REGISTRY[strategy_id]()
