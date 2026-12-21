"""Run A2 (propbt/strategy/overnight_sweep.py) through the engine. The caller supplies the bars."""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import pandas as pd

from propbt.config import (
    PropRulesConfig,
    load_contracts,
    load_execution,
    load_prop_rules,
    load_sessions,
)
from propbt.data import quality
from propbt.data.rolls import RollSchedule
from propbt.data.sessions import tag_sessions
from propbt.engine.backtester import BacktestResult, run_backtest
from propbt.reporting.metrics import Trade, pair_trades
from propbt.strategy.overnight_sweep import (
    OvernightSweepConfig,
    OvernightSweepReclaim,
    a2_prop_rules,
)


@dataclass(frozen=True)
class A2Run:
    result: BacktestResult
    trades: list[Trade]
    prop_rules: PropRulesConfig
    double_reclaim_days: list  # days one bar reclaimed both sides (no trade); datetime.date


def run_a2(
    df: pd.DataFrame, config: OvernightSweepConfig, prop_rules: PropRulesConfig | None = None,
    roll_schedule: RollSchedule | None = None,
) -> A2Run:
    """`roll_schedule` goes with data version 2 bars (propbt/data/versions.py)."""
    contracts, sessions, execution = load_contracts(), load_sessions(), load_execution()
    spec = contracts[config.symbol]
    rules = a2_prop_rules(prop_rules if prop_rules is not None else load_prop_rules(), config)
    strategy = OvernightSweepReclaim(config, spec)
    result = run_backtest(
        df, symbol=config.symbol, strategy=strategy, contracts=contracts, prop_rules_config=rules,
        sessions_config=sessions, slippage_ticks=execution.slippage_ticks, roll_schedule=roll_schedule,
        excluded_days=quality.excluded_days(),
    )
    # Each trade's R is measured against its own fill-to-stop distance, as for A1.
    trades = [
        dataclasses.replace(
            t, risk_dollars=abs(t.entry_price - (t.entry_price if t.sl_price is None else t.sl_price))
            * spec.point_value * t.contracts)
        for t in pair_trades(result.fills, tag_sessions(df, sessions)["session"])
    ]
    return A2Run(result=result, trades=trades, prop_rules=rules, double_reclaim_days=strategy.double_reclaim_days)
