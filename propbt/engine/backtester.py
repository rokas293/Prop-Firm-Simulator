"""The offline backtest: tag a whole frame of bars, then step the engine over
it until the Combine resolves or the data ends.

The bar loop itself -- and with it the end-to-end no-look-ahead guarantee
(fills for decisions on STRICTLY earlier bars, then mark-to-market, then prop
rules, and only then the strategy, which sees `history = bars[: i+1]`) -- lives
in `propbt.engine.stepper.EngineStepper`, so that Autopilot's replay session
and this function are one computation. See that module's docstring, and
tests/test_backtester.py for the structural tests.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import AbstractSet, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import pandas as pd

from propbt.config import ContractSpec, PropRulesConfig, SessionsConfig
from propbt.data.rolls import RollSchedule
from propbt.engine.broker import Rejection
from propbt.engine.convention import V3, EngineConvention
from propbt.engine.decisions import DecisionLog
from propbt.engine.events import Fill
from propbt.engine.prop_rules import CombineResult
from propbt.engine.stepper import EngineStepper, EquityLogRow  # noqa: F401 -- EquityLogRow is re-exported
from propbt.strategy.base import Strategy


@dataclass
class BacktestResult:
    combine: CombineResult
    fills: List[Fill]
    equity_curve: List[Tuple[pd.Timestamp, float]]
    rejections: List[Rejection]
    equity_log: List[EquityLogRow]
    # The account-judging convention the run followed (propbt/engine/convention.py): 1 close-marked, 2 R1.
    engine_convention: int = 3


ON_BARS_EVERY = 500


def run_backtest(
    df: pd.DataFrame,
    symbol: str,
    strategy: Strategy,
    contracts: Dict[str, ContractSpec],
    prop_rules_config: PropRulesConfig,
    sessions_config: SessionsConfig,
    slippage_ticks: int = 1,
    trading_start_ts: Optional[pd.Timestamp] = None,
    decisions: Optional[DecisionLog] = None,
    news_events: Optional[Sequence[pd.Timestamp]] = None,
    convention: EngineConvention = V3,
    on_bars: Optional[Callable[[int], None]] = None,
    roll_schedule: Optional[RollSchedule] = None,
    excluded_days: AbstractSet[dt.date] = frozenset(),
    cash_events: Optional[Mapping[int, Sequence[float]]] = None,
) -> BacktestResult:
    """`trading_start_ts`, if given, lets `df` include bars BEFORE trading
    actually starts (e.g. a Combine attempt wants swing/consolidation/fair-
    value context from before its own start date). Bars before it are
    skipped entirely -- no fills, no prop-rule tracking, no strategy calls
    -- but they still count as `history` once trading does start, since
    that's legitimate already-happened market data, not a look-ahead.

    `decisions`, if given, is a recorder the stepper completes as it goes
    (propbt/engine/decisions.py); the strategy's legs write into it only if they
    were built with the same log. It changes no fill, order or number.

    `on_bars`, if given, is called with the number of real bars processed so far every `ON_BARS_EVERY`
    bars (a progress hook; it may raise to abandon the run). It observes only: with or without it the
    same bars go through the same stepper, so every fill and number is identical.

    `news_events` (high-impact event instants, UTC) is only read when the rule set has
    `no_news` on; the holding restrictions need nothing but the config. With every
    restriction off (every existing config) the run is byte-for-byte what it was.

    `roll_schedule` goes with bars of data version 2 (`propbt.data.versions.roll_schedule`): a position is
    closed on the last bar before a contract switch. None for version 1.

    `excluded_days`: trading days on which no position is opened. Research entry points pass
    `propbt.data.quality.excluded_days()`.

    `cash_events`: {bar ts in UTC ns: realised amounts credited at that bar} -- see EngineStepper. None changes nothing.
    """
    stepper = EngineStepper(
        symbol=symbol, contracts=contracts, prop_rules_config=prop_rules_config,
        sessions_config=sessions_config, slippage_ticks=slippage_ticks,
        strategy=strategy, trading_start_ts=trading_start_ts, decisions=decisions,
        news_events=news_events, convention=convention, roll_schedule=roll_schedule, excluded_days=excluded_days,
        cash_events=cash_events,
    )
    stepper.append(df)
    if on_bars is None:
        stepper.run()
    else:
        done = 0
        while stepper.step() is not None:
            done += 1
            if done % ON_BARS_EVERY == 0:
                on_bars(done)
        on_bars(done)

    combine_result = stepper.finalize()
    return BacktestResult(
        combine=combine_result,
        fills=stepper.portfolio.fills,
        equity_curve=stepper.portfolio.equity_curve,
        rejections=stepper.rejections,
        equity_log=stepper.equity_log,
        engine_convention=convention.version,
    )
