"""The strategy registry. A strategy says how its signals are recorded from the REAL engine, how a signal is sized
and targeted, which sweep dimensions can act on it, and which engine strategy the parity gate replays.

A new native strategy is one class here; nothing else changes. A strategy keeps its OWN sizing rule: session_open
trades one contract when the risk cannot buy one (E2's rule), A1 does not trade (its own rule).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import math
from abc import ABC, abstractmethod
from typing import ClassVar

import numpy as np
import pandas as pd

from propbt.config import PropRulesConfig
from propbt.data import versions
from propbt.data.sessions import session_anchor_utc, tag_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.events import Order
from propbt.eval_lab.context import Context
from propbt.eval_lab.sim import KIND_MARKET, KIND_STOP
from propbt.research.pass_lab.guard import assert_in_sample
from propbt.research.pass_lab.policy import STRATEGY_CONFIG_PATH as SESSION_OPEN_CONFIG
from propbt.research.pass_lab.policy import build_policy, null_side
from propbt.research.pass_lab.signals import record_signals as record_session_open
from propbt.research.pass_lab.signals import unconstrained
from propbt.strategy.base import BarState
from propbt.strategy.opening_range import (
    DEFAULT_CONFIG_PATH as A1_CONFIG,
)
from propbt.strategy.opening_range import (
    OpeningRangeBreakout,
    a1_prop_rules,
    load_opening_range_config,
)

WARMUP_DAYS = 5
NULL_ORDER_REASON = "eval_lab_null:"     # + the sign of the price move that triggers it (parity.py)
SIGNAL_DTYPES = {
    "ts_ns": np.int64,        # the decision bar; the order fills on the next bar
    "side": np.int8,          # the strategy's side
    "kind": np.int8,          # sim.KIND_*
    "level": np.float64,      # STOP: the level
    "sl_points": np.float64,
    "leg": np.int8,
    "fill_ts_ns": np.int64,   # the bar the engine filled on, or -1 when the recording placed no order
    "exit_ts_ns": np.int64,   # scripted exit: the bar whose close ends it, or -1
    "tp_points": np.float64,  # the target's distance from the level, inf for none, NaN to let the config's target_r say
}
_DEFAULTS = {"tp_points": np.nan}


def signal_arrays(rows: dict[str, list]) -> dict[str, np.ndarray]:
    n = len(rows.get("ts_ns", []))
    return {
        name: (np.full(n, _DEFAULTS[name], dtype=dtype) if name in _DEFAULTS and not len(rows.get(name, []))
               else np.array(rows.get(name, []), dtype=dtype))
        for name, dtype in SIGNAL_DTYPES.items()
    }


class EvalStrategy(ABC):
    id: str
    kind: str = "native"
    sizing: str = "risk"                       # "risk" ($ per trade) or "contracts" (fixed)
    floor: str = "skip"                        # what happens when the risk cannot buy one contract
    dimensions: ClassVar[frozenset[str]] = frozenset()     # of target_r, max_trades, profit_stop, session_arm
    blocks_decisions: bool = False
    first_per_bar: bool = False
    max_contracts: int | None = None
    code_files: ClassVar[tuple[str, ...]] = ()

    @abstractmethod
    def params(self) -> dict:
        """What fixes this variant of the strategy (everything the sweep does not)."""

    def prop_rules(self, base: PropRulesConfig) -> PropRulesConfig:
        return base

    def tp_points(self, sl_points: np.ndarray, target_r: float, tick_size: float) -> np.ndarray:
        return sl_points * target_r

    def tv_priced_trades(self) -> list[dict]:
        """Trades the strategy could not be replayed on our bars, to be credited at the prices its source gave
        (`run.event_credits`): dicts of `side`, `points`, `entry_ts_ns`, `exit_ts_ns`. None for every native strategy."""
        return []

    @abstractmethod
    def record_window(
        self, df: pd.DataFrame, symbol: str, data_version: int, first_day: dt.date, end_ts: pd.Timestamp, ctx: Context,
    ) -> dict[str, np.ndarray]:
        """Every signal from `first_day`'s open up to `end_ts`, recorded once with the real engine."""

    @abstractmethod
    def engine_strategy(self, config, symbol: str, ctx: Context, null_seed: int | None):
        """A fresh engine strategy for one attempt under `config`, for the parity gate."""


class SessionOpen(EvalStrategy):
    """E2's session-open legs: the regression anchor."""

    id = "session_open"
    floor = "one_lot"
    dimensions = frozenset({"target_r", "max_trades", "profit_stop", "session_arm"})
    blocks_decisions = True
    first_per_bar = True
    code_files = ("strategy/session_open.py", "strategy/base.py", "research/pass_lab/signals.py",
                  "research/pass_lab/policy.py", "config/strategy_session_open.yaml")

    def params(self) -> dict:
        return {"config": SESSION_OPEN_CONFIG.read_text(encoding="utf-8").replace("\r\n", "\n")}

    def record_window(self, df, symbol, data_version, first_day, end_ts, ctx):
        rows = record_session_open(df, symbol, first_day, end_ts, ctx.contracts, ctx.base_rules, ctx.sessions)
        n = len(rows)
        return signal_arrays({
            "ts_ns": [r[0] for r in rows], "leg": [r[1] for r in rows], "side": [r[2] for r in rows],
            "sl_points": [r[3] for r in rows], "kind": [KIND_MARKET] * n, "level": [0.0] * n,
            "fill_ts_ns": [-1] * n, "exit_ts_ns": [-1] * n,
        })

    def engine_strategy(self, config, symbol, ctx, null_seed):
        from propbt.research.pass_lab.grid import PassLabConfig

        legacy = PassLabConfig(config.risk_usd, config.target_r, config.max_trades, config.profit_stop,
                               config.dll_on, config.consistency, config.session_arm)
        return build_policy(legacy, symbol, "A" if null_seed is None else "B", ctx.contracts, ctx.base_rules,
                            ctx.sessions, null_seed)


class _OrderRecorder:
    """Passes a strategy's orders through to the engine and notes each one's levels."""

    def __init__(self, inner):
        self.inner = inner
        self.orders: dict[tuple[int, int], tuple[float, float]] = {}

    def on_bar(self, state: BarState) -> list[Order]:
        orders = self.inner.on_bar(state)
        for order in orders:
            self.orders[(order.ts.value, order.side.sign)] = (order.limit_price, order.sl_price)
        return orders


class _CoinFlip:
    """The null of a stop-entry strategy: the same trigger, level and stop/target distances, a coin-flip side."""

    def __init__(self, inner, seed: int):
        self.inner = inner
        self.seed = seed

    def on_bar(self, state: BarState) -> list[Order]:
        out = []
        for order in self.inner.on_bar(state):
            trigger = order.side.sign
            side = null_side(self.seed, order.ts.value)
            sl = abs(order.limit_price - order.sl_price)
            tp = abs(order.tp_price - order.limit_price)
            out.append(dataclasses.replace(
                order, side=side, sl_price=order.limit_price - side.sign * sl,
                tp_price=order.limit_price + side.sign * tp, reason=f"{NULL_ORDER_REASON}{trigger}",
            ))
        return out


class A1(EvalStrategy):
    """The New York opening-range breakout: a stop entry at the range edge, at most one a day."""

    id = "a1"
    floor = "skip"
    dimensions = frozenset({"target_r"})
    code_files = ("strategy/opening_range.py", "strategy/base.py", "research/pass_lab/signals.py",
                  "config/strategy_a1.yaml")

    def __init__(self):
        self.config = load_opening_range_config(A1_CONFIG)
        self.max_contracts = self.config.max_contracts

    def params(self) -> dict:
        c = self.config
        return {"or_minutes": c.or_minutes, "window_start": c.window_start, "window_end": c.window_end,
                "flat_by": c.flat_by, "max_contracts": c.max_contracts}

    def prop_rules(self, base):
        return a1_prop_rules(base, self.config)

    def tp_points(self, sl_points, target_r, tick_size):
        """`OpeningRangeBreakout._target`: `target_r` ranges on the tick grid; between ticks, the farther one."""
        return np.array([math.ceil(target_r * sl / tick_size - 1e-9) * tick_size for sl in sl_points], dtype=np.float64)

    def record_window(self, df, symbol, data_version, first_day, end_ts, ctx):
        start_ts = session_anchor_utc(first_day, "globex_reopen", ctx.sessions)
        window = df.loc[(df.index >= start_ts - pd.Timedelta(days=WARMUP_DAYS)) & (df.index < end_ts)]
        assert_in_sample(window, ctx.sessions)
        config = dataclasses.replace(self.config, symbol=symbol, contracts=1, risk_dollars=None)
        recorder = _OrderRecorder(OpeningRangeBreakout(config, ctx.contracts[symbol]))
        result = run_backtest(
            window, symbol=symbol, strategy=recorder, contracts=ctx.contracts,
            prop_rules_config=unconstrained(self.prop_rules(ctx.base_rules)), sessions_config=ctx.sessions,
            slippage_ticks=ctx.slippage_ticks, trading_start_ts=start_ts,
            roll_schedule=versions.roll_schedule(symbol, data_version),
        )
        rows: dict[str, list] = {name: [] for name in SIGNAL_DTYPES}
        for fill in result.fills:
            if fill.order_ts is None:      # an exit
                continue
            sign = fill.side.sign
            level, stop = recorder.orders[(fill.order_ts.value, sign)]
            for name, value in (("ts_ns", fill.order_ts.value), ("side", sign), ("kind", KIND_STOP), ("level", level),
                                ("sl_points", abs(level - stop)), ("leg", 0), ("fill_ts_ns", fill.ts.value),
                                ("exit_ts_ns", -1)):
                rows[name].append(value)
        return signal_arrays(rows)

    def engine_strategy(self, config, symbol, ctx, null_seed):
        swept = dataclasses.replace(self.config, symbol=symbol, contracts=None, risk_dollars=float(config.risk_usd),
                                    target_r=config.target_r)
        inner = OpeningRangeBreakout(swept, ctx.contracts[symbol])
        return inner if null_seed is None else _CoinFlip(inner, null_seed)


NATIVE = {"session_open": SessionOpen, "a1": A1}


def get_strategy(strategy_id: str) -> EvalStrategy:
    """A native strategy by id, or an imported trade list by `import_<id>`."""
    if strategy_id in NATIVE:
        return NATIVE[strategy_id]()
    if strategy_id.startswith("import_"):
        from propbt.eval_lab.trades import (  # trades imports this module
            PREFIX,
            TradeList,
        )

        return TradeList(strategy_id.removeprefix(PREFIX))
    raise KeyError(f"unknown strategy {strategy_id!r}; known: {sorted(NATIVE)}")


def bar_table(df: pd.DataFrame, sessions) -> pd.DatetimeIndex:
    """The timestamps the engine walks (halt bars skipped)."""
    tagged = tag_sessions(df, sessions)
    return tagged.index[tagged["trading_day"].notna().to_numpy()]
