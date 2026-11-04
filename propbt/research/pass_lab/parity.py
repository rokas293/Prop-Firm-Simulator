"""Fast simulator vs the real engine, attempt by attempt (docs/experiments/E2_prereg.md section 8)."""
from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from propbt.config import ContractSpec, PropRulesConfig, SessionsConfig
from propbt.engine.convention import V3
from propbt.engine.events import FillType
from propbt.research.pass_lab.fastsim import (
    EVENT_NAMES, STATUS_FAILED, STATUS_INCOMPLETE, STATUS_PASSED, Market, arm_signals, first_per_bar, make_terms,
    run_signals, simulate,
)
from propbt.research.pass_lab.grid import ParityCase, max_micros, rules_for
from propbt.research.pass_lab.guard import assert_in_sample
from propbt.sim.combine import run_combine_attempt
from propbt.strategy.base import Strategy

BALANCE_TOLERANCE = 1e-6

_STATUS_NAME = {STATUS_PASSED: "passed", STATUS_FAILED: "failed", STATUS_INCOMPLETE: "incomplete"}
_FILL_FIELD = {
    FillType.ENTRY: "n_entries", FillType.STOP_LOSS: "n_sl", FillType.TAKE_PROFIT: "n_tp",
    FillType.DAILY_LOCK_FLATTEN: "n_lock", FillType.MLL_BREACH_FLATTEN: "n_mll",
    FillType.SESSION_CLOSE_FLATTEN: "n_close",
}
FILL_FIELDS = tuple(_FILL_FIELD.values())


@dataclass(frozen=True)
class Outcome:
    status: str
    fail_reason: Optional[str]
    end_ts_ns: Optional[int]
    n_days: int
    fills: Dict[str, int]
    n_rejected: int
    balance: float
    events: int = 0


def engine_outcome(
    df: pd.DataFrame, case: ParityCase, start: dt.date, end_ts: pd.Timestamp, strategy_factory: Callable[[], Strategy],
    contracts: Dict[str, ContractSpec], base_rules: PropRulesConfig, sessions: SessionsConfig, slippage_ticks: int,
) -> Outcome:
    window = df.loc[df.index < end_ts]
    assert_in_sample(window, sessions)
    attempt = run_combine_attempt(
        window, case.symbol, strategy_factory, contracts, rules_for(case.config, base_rules), sessions,
        start_date=start, slippage_ticks=slippage_ticks, convention=V3,
    )
    combine = attempt.combine
    counts = Counter(f.fill_type for f in attempt.fills)
    end_ts_ns = combine.pass_ts or combine.fail_ts
    return Outcome(
        status=combine.status, fail_reason=combine.fail_reason, end_ts_ns=None if end_ts_ns is None else end_ts_ns.value,
        n_days=len(combine.day_logs), fills={_FILL_FIELD[t]: counts.get(t, 0) for t in _FILL_FIELD},
        n_rejected=len(attempt.rejections), balance=float(combine.final_balance),
    )


def fast_outcomes(
    market: Market, signals: Dict[str, np.ndarray], case: ParityCase, first_bars: np.ndarray, end_bars: np.ndarray,
    contracts: Dict[str, ContractSpec], base_rules: PropRulesConfig, slippage_ticks: int,
) -> List[Outcome]:
    spec = contracts[case.symbol]
    arm = arm_signals(first_per_bar(signals), market.session, case.config.session_arm)
    run = run_signals(arm, case.config, spec, max_micros(rules_for(case.config, base_rules)), case.null_seed)
    result = simulate(market, run, make_terms(case.config, base_rules, spec, slippage_ticks), first_bars, end_bars)
    outcomes = []
    for a in range(len(first_bars)):
        status = int(result["status"][a])
        end_bar = int(result["end_bar"][a])
        outcomes.append(Outcome(
            status=_STATUS_NAME[status], fail_reason="mll_breach" if status == STATUS_FAILED else None,
            end_ts_ns=None if end_bar < 0 else int(market.ts_ns[end_bar]), n_days=int(result["n_days"][a]),
            fills={name: int(result[name][a]) for name in FILL_FIELDS}, n_rejected=int(result["n_rejected"][a]),
            balance=float(result["balance"][a]), events=int(result["events"][a]),
        ))
    return outcomes


def differences(engine: Outcome, fast: Outcome) -> List[str]:
    """Everything that differs, per the pre-registered meaning of "match". Empty = a match."""
    diffs = []
    for name in ("status", "fail_reason", "end_ts_ns", "n_days", "fills", "n_rejected"):
        a, b = getattr(engine, name), getattr(fast, name)
        if a != b:
            diffs.append(f"{name}: engine {a} vs fast {b}")
    if abs(engine.balance - fast.balance) > BALANCE_TOLERANCE:
        diffs.append(f"balance: engine {engine.balance!r} vs fast {fast.balance!r}")
    return diffs


def event_counts(outcomes: Sequence[Outcome]) -> Dict[str, int]:
    counts = {name: 0 for name in EVENT_NAMES.values()}
    for outcome in outcomes:
        for bit, name in EVENT_NAMES.items():
            if outcome.events & bit:
                counts[name] += 1
    return counts
