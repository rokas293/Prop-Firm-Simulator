"""The repo config every Eval Lab stage runs under."""
from __future__ import annotations

from dataclasses import dataclass

from propbt.config import (
    ContractSpec,
    PropRulesConfig,
    SessionsConfig,
    load_contracts,
    load_execution,
    load_prop_rules,
    load_sessions,
)


@dataclass(frozen=True)
class Context:
    contracts: dict[str, ContractSpec]
    base_rules: PropRulesConfig
    sessions: SessionsConfig
    slippage_ticks: int


def load_context() -> Context:
    return Context(load_contracts(), load_prop_rules(), load_sessions(), load_execution().slippage_ticks)
