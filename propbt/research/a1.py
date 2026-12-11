"""Run A1 (propbt/strategy/opening_range.py) through the engine. The caller supplies the bars."""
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
from propbt.strategy.opening_range import (
    OpeningRangeBreakout,
    OpeningRangeConfig,
    a1_prop_rules,
)


@dataclass(frozen=True)
class A1Run:
    result: BacktestResult
    trades: list[Trade]
    prop_rules: PropRulesConfig   # what the run was judged by, A1's flat time included


def limits_off(prop_rules: PropRulesConfig) -> PropRulesConfig:
    """The same costs, cap and close with nothing that ends or locks the run: for reading a strategy's
    trades over a whole window. Not a Combine; its pass/fail verdict means nothing."""
    return dataclasses.replace(
        prop_rules, profit_target=1e12, mll_initial_offset=1e12, mll_freeze_trigger_balance=None,
        mll_freeze_floor=None, daily_loss_limit=None, consistency_max_pct=None,
    )


def run_a1(
    df: pd.DataFrame, config: OpeningRangeConfig, prop_rules: PropRulesConfig | None = None,
    roll_schedule: RollSchedule | None = None,
) -> A1Run:
    """`roll_schedule` goes with data version 2 bars (propbt/data/versions.py)."""
    contracts, sessions, execution = load_contracts(), load_sessions(), load_execution()
    spec = contracts[config.symbol]
    rules = a1_prop_rules(prop_rules if prop_rules is not None else load_prop_rules(), config)
    result = run_backtest(
        df, symbol=config.symbol, strategy=OpeningRangeBreakout(config, spec), contracts=contracts,
        prop_rules_config=rules, sessions_config=sessions, slippage_ticks=execution.slippage_ticks,
        roll_schedule=roll_schedule, excluded_days=quality.excluded_days(),
    )
    # A1's risk is the day's range, so each trade's R is measured against its own fill-to-stop distance.
    trades = [
        dataclasses.replace(t, risk_dollars=abs(t.entry_price - t.sl_price) * spec.point_value * t.contracts)
        for t in pair_trades(result.fills, tag_sessions(df, sessions)["session"])
    ]
    return A1Run(result=result, trades=trades, prop_rules=rules)
