"""PassLabPolicy: the real session-open legs, wrapped with E2's sizing, targets and few-trades rules
(docs/experiments/E2_prereg.md section 5). It is an ordinary Strategy, so an attempt under it runs
through the unchanged engine; `fastsim` must reproduce exactly what this does.

The legs run on every bar the engine calls this for, whatever the wrapper then decides, so their
internal state is the same as in the signal recording. Nothing here reads a bar past `state.bar`.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Callable, Dict, List, Optional

import pandas as pd

from propbt.config import CONFIG_DIR, ContractSpec, PropRulesConfig, SessionsConfig
from propbt.engine.events import Order, Side
from propbt.engine.restrictions import HoldingRule, holding_refusal, restrictions_for
from propbt.research.pass_lab.grid import (
    STRATEGY_FILTERED, STRATEGY_NULL, STRATEGY_SESSION_OPEN, PassLabConfig, max_micros, rules_for, size_for,
)
from propbt.strategy.base import BarState, Strategy
from propbt.strategy.session_open import build_strategy, load_session_open_config

STRATEGY_CONFIG_PATH = CONFIG_DIR / "strategy_session_open.yaml"
_ONE_BAR = pd.Timedelta(minutes=1)
_MASK = (1 << 64) - 1

# The Strategy C hook (the top confluence bucket, after E1). None = every signal is eligible.
EntryFilter = Callable[[BarState, Order], bool]


def _splitmix64(x: int) -> int:
    x = (x + 0x9E3779B97F4A7C15) & _MASK
    z = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
    return z ^ (z >> 31)


def null_side(seed: int, decision_ts_ns: int) -> Side:
    """A coin flip that is a pure function of (seed, decision time): a signal that gets skipped cannot
    shift the flips of the signals after it, so the same seed means the same bets in every config."""
    return Side.LONG if _splitmix64(_splitmix64(seed) ^ decision_ts_ns) >> 63 else Side.SHORT


class PassLabPolicy:
    """Strategy: on_bar(state) -> orders (propbt/strategy/base.py)."""

    def __init__(
        self,
        inner: Strategy,
        config: PassLabConfig,
        point_value: float,
        max_contracts: int,
        holding: HoldingRule,
        null_seed: Optional[int] = None,
        entry_filter: Optional[EntryFilter] = None,
    ):
        self.inner = inner
        self.config = config
        self.point_value = point_value
        self.max_contracts = max_contracts
        self.holding = holding
        self.null_seed = null_seed
        self.entry_filter = entry_filter
        self._day: Optional[dt.date] = None
        self._day_open_balance = 0.0
        self._orders_today = 0
        self.n_orders = 0
        self.n_cap_binds = 0
        self.n_floor_overshoots = 0

    def on_bar(self, state: BarState) -> List[Order]:
        signals = self.inner.on_bar(state)

        if state.trading_day != self._day:
            self._day = state.trading_day
            self._day_open_balance = state.balance
            self._orders_today = 0

        if not signals or state.open_positions or self._orders_today >= self.config.max_trades:
            return []
        stop = self.config.profit_stop
        if stop is not None and state.balance - self._day_open_balance >= stop:
            return []
        # An order decided here would fill at or after the flat-by time.
        if holding_refusal(self.holding, state.bar.ts + _ONE_BAR):
            return []
        if self.config.session_arm == "ny_only" and state.bar.session != "ny":
            return []

        for signal in signals:     # continuation first: SessionOpenStrategy returns the legs in that order
            if self.entry_filter is not None and not self.entry_filter(state, signal):
                continue
            return [self._sized(signal)]
        return []

    def _sized(self, signal: Order) -> Order:
        size = size_for(self.config.risk_usd, signal.sl_points, self.point_value, self.max_contracts)
        self._orders_today += 1
        self.n_orders += 1
        self.n_cap_binds += size.cap_binds
        self.n_floor_overshoots += size.floor_overshoots
        side = signal.side if self.null_seed is None else null_side(self.null_seed, signal.ts.value)
        return dataclasses.replace(
            signal, side=side, contracts=size.contracts, tp_points=signal.sl_points * self.config.target_r,
        )


def build_policy(
    config: PassLabConfig,
    symbol: str,
    strategy: str,
    contracts: Dict[str, ContractSpec],
    base_rules: PropRulesConfig,
    sessions_config: SessionsConfig,
    null_seed: Optional[int] = None,
) -> PassLabPolicy:
    """A fresh policy over fresh legs: the strategy factory for one attempt."""
    if strategy == STRATEGY_FILTERED:
        raise NotImplementedError("Strategy C needs E1's top confluence bucket; only its hook exists")
    if strategy not in (STRATEGY_SESSION_OPEN, STRATEGY_NULL):
        raise ValueError(f"unknown strategy {strategy!r}")
    if (strategy == STRATEGY_NULL) != (null_seed is not None):
        raise ValueError("the null needs a seed, and only the null takes one")
    rules = rules_for(config, base_rules)
    return PassLabPolicy(
        inner=build_strategy(load_session_open_config(str(STRATEGY_CONFIG_PATH)), sessions_config),
        config=config,
        point_value=contracts[symbol].point_value,
        max_contracts=max_micros(rules),
        holding=restrictions_for(rules).holding,
        null_seed=null_seed,
    )
