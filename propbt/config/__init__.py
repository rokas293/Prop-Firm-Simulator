"""YAML config loaders. Nothing here hardcodes strategy/prop-rule values --
edit the .yaml files in this directory, not this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

import yaml

CONFIG_DIR = Path(__file__).parent
PROJECT_ROOT = CONFIG_DIR.parent.parent


def _load_yaml(name: str) -> dict:
    path = CONFIG_DIR / name
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass(frozen=True)
class ContractSpec:
    symbol: str
    point_value: float
    tick_size: float
    tick_value: float
    is_micro: bool


def load_contracts(path: str = "contracts.yaml") -> Dict[str, ContractSpec]:
    raw = _load_yaml(path)
    return {
        sym: ContractSpec(
            symbol=sym,
            point_value=float(spec["point_value"]),
            tick_size=float(spec["tick_size"]),
            tick_value=float(spec["tick_value"]),
            is_micro=bool(spec["is_micro"]),
        )
        for sym, spec in raw.items()
    }


@dataclass(frozen=True)
class SessionAnchor:
    hour: int
    minute: int


@dataclass(frozen=True)
class TradingDayBoundary:
    close_hour: int
    close_minute: int
    reopen_hour: int
    reopen_minute: int


@dataclass(frozen=True)
class SessionsConfig:
    timezone: str
    anchors: Dict[str, SessionAnchor]
    trading_day_boundary: TradingDayBoundary


def load_sessions(path: str = "sessions.yaml") -> SessionsConfig:
    raw = _load_yaml(path)
    anchors = {
        name: SessionAnchor(hour=int(a["hour"]), minute=int(a["minute"]))
        for name, a in raw["anchors"].items()
    }
    tdb = raw["trading_day_boundary"]
    return SessionsConfig(
        timezone=raw["timezone"],
        anchors=anchors,
        trading_day_boundary=TradingDayBoundary(
            close_hour=int(tdb["close_hour"]),
            close_minute=int(tdb["close_minute"]),
            reopen_hour=int(tdb["reopen_hour"]),
            reopen_minute=int(tdb["reopen_minute"]),
        ),
    )


MLL_TYPES = ("static", "eod_trailing", "intraday_trailing")


@dataclass(frozen=True)
class PropRulesConfig:
    """What PropRulesTracker enforces. prop_rules.yaml (Topstep $50k) fills every
    field; a custom rule set (FXR_V2_SPEC.md section 4, G6) may leave the optional
    ones None, meaning "this rule is not part of the account":
      - daily_loss_limit None: no daily lock,
      - consistency_max_pct None: no consistency rule (target alone passes),
      - max_open_contracts None: no position cap (enforced by the caller, not the tracker),
      - mll_freeze_trigger_balance / mll_freeze_floor None: the trailing floor never freezes.
    mll_type picks how the floor moves: "static" never, "eod_trailing" on the end-of-day
    balance (Topstep), "intraday_trailing" on the live equity high-water mark.
    """
    start_balance: float
    profit_target: float
    mll_initial_offset: float
    mll_freeze_trigger_balance: Optional[float]
    mll_freeze_floor: Optional[float]
    daily_loss_limit: Optional[float]
    consistency_max_pct: Optional[float]
    max_open_contracts: Optional[int]
    commissions: Dict[str, float]
    mll_type: str = "eod_trailing"
    # Holding / news restrictions (FXR_V2_SPEC.md section 8, G10c). Off unless a rule set
    # turns them on, so `load_prop_rules()` and every config the offline research runs
    # keep the loop they always had. `close_time` is ET "HH:MM"; the news calendar itself
    # is handed to the stepper, not carried here.
    no_overnight: bool = False
    no_weekend: bool = False
    no_news: bool = False
    news_window_minutes: int = 5
    close_time: Optional[str] = None


BREACH_CHECK_VALUES = ("bar_adverse_extreme",)


def load_prop_rules(path: str = "prop_rules.yaml") -> PropRulesConfig:
    """The Topstep rule set the offline research, Autopilot and the manual preset share.

    R1: `max_loss_limit.breach_check` must name the convention the engine implements (a bar's
    adverse extreme), and `holding.flat_by_et` turns the engine's no-overnight rule on at that
    time (flat by 16:10 ET). Both used to be comments the loader never read."""
    raw = _load_yaml(path)
    breach = raw["max_loss_limit"].get("breach_check")
    if breach not in BREACH_CHECK_VALUES:
        raise ValueError(
            f"{path}: max_loss_limit.breach_check is {breach!r}; the engine implements {BREACH_CHECK_VALUES}"
        )
    flat_by = (raw.get("holding") or {}).get("flat_by_et")
    holding = {"no_overnight": True, "close_time": str(flat_by)} if flat_by is not None else {}
    return PropRulesConfig(
        start_balance=float(raw["account"]["start_balance"]),
        profit_target=float(raw["account"]["profit_target"]),
        mll_initial_offset=float(raw["max_loss_limit"]["initial_offset"]),
        mll_freeze_trigger_balance=float(raw["max_loss_limit"]["freeze_trigger_balance"]),
        mll_freeze_floor=float(raw["max_loss_limit"]["freeze_floor"]),
        daily_loss_limit=float(raw["daily_loss_limit"]["amount"]),
        consistency_max_pct=float(raw["consistency_rule"]["max_single_day_pct_of_profit"]),
        max_open_contracts=int(raw["position_limit"]["max_open_contracts"]),
        commissions={k: float(v) for k, v in raw["commissions"].items()},
        **holding,
    )


def load_flat_by_et(path: str = "prop_rules.yaml") -> Optional[str]:
    """The ET "HH:MM" every position must be flat by (prop_rules.yaml `holding.flat_by_et`),
    or None when the file records none. `load_prop_rules()` enforces it (R1)."""
    raw = _load_yaml(path)
    value = (raw.get("holding") or {}).get("flat_by_et")
    return None if value is None else str(value)


@dataclass(frozen=True)
class ExecutionConfig:
    slippage_ticks: int


def load_execution(path: str = "execution.yaml") -> ExecutionConfig:
    raw = _load_yaml(path)
    return ExecutionConfig(slippage_ticks=int(raw["slippage_ticks"]))


def load_data_paths(path: str = "data.yaml") -> Dict[str, Path]:
    raw = _load_yaml(path)
    paths = {}
    for sym, spec in raw["symbols"].items():
        if not spec.get("active", True):
            continue
        p = Path(spec["path"])
        paths[sym] = p if p.is_absolute() else PROJECT_ROOT / p
    return paths
