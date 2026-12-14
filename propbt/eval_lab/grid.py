"""The sweep spec: lists per dimension, with a cap. A dimension that cannot act on a strategy is collapsed to one
value, so the number of configs shown (and counted against the best-of-N caveat) is the honest one."""
from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import product

MAX_CONFIGS = 5000
MIN_SEEDS = 20
DEFAULT_HORIZON_DAYS = 60
SESSION_ARMS = ("first_signal", "ny_only")


@dataclass(frozen=True)
class Config:
    """None means the dimension does not exist for this strategy (profit_stop None also means "no stop")."""
    risk_usd: float | None
    contracts: int | None
    target_r: float | None
    max_trades: int | None
    profit_stop: float | None
    dll_on: bool
    consistency: float
    session_arm: str | None

    @property
    def id(self) -> str:
        """For session_open this is E2's id."""
        parts = [f"r{self.risk_usd:g}" if self.contracts is None else f"n{self.contracts}"]
        if self.target_r is not None:
            parts.append(f"t{self.target_r:g}")
        if self.max_trades is not None:
            parts.append(f"m{self.max_trades}")
            parts.append("psnone" if self.profit_stop is None else f"ps{self.profit_stop:g}")
        parts.append("dllon" if self.dll_on else "dlloff")
        parts.append(f"c{round(self.consistency * 100)}")
        if self.session_arm is not None:
            parts.append(self.session_arm)
        return "_".join(parts)


def _tuple(values) -> tuple:
    return tuple(values) if values is not None else ()


@dataclass(frozen=True)
class GridSpec:
    strategy: str
    symbol: str
    data_version: int
    risk_usd: tuple[float, ...] = ()
    contracts: tuple[int, ...] = ()
    target_r: tuple[float, ...] = ()
    max_trades: tuple[int, ...] = ()
    profit_stop: tuple[float | None, ...] = ()
    dll_on: tuple[bool, ...] = (True,)
    consistency: tuple[float, ...] = (0.55,)
    session_arm: tuple[str, ...] = ()
    seeds: int = MIN_SEEDS
    horizon_days: int = DEFAULT_HORIZON_DAYS

    @classmethod
    def from_dict(cls, raw: dict) -> GridSpec:
        fields = {f.name for f in dataclasses.fields(cls)}
        unknown = sorted(set(raw) - fields)
        if unknown:
            raise ValueError(f"unknown spec keys: {unknown}")
        values = dict(raw)
        for name in ("risk_usd", "contracts", "target_r", "max_trades", "profit_stop", "dll_on", "consistency",
                     "session_arm"):
            if name in values:
                values[name] = _tuple(values[name])
        return cls(**values)

    def to_dict(self) -> dict:
        return {f.name: list(v) if isinstance(v := getattr(self, f.name), tuple) else v for f in dataclasses.fields(self)}


def _positive(name: str, values: Sequence, integer: bool = False) -> None:
    for v in values:
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
            raise ValueError(f"{name} must hold positive numbers, not {v!r}")
        if integer and v != int(v):
            raise ValueError(f"{name} must hold whole numbers, not {v!r}")


def validate(spec: GridSpec, strategy) -> GridSpec:
    """The spec as this strategy can run it: unsupported dimensions dropped, values checked and de-duplicated."""
    if spec.seeds < MIN_SEEDS:
        raise ValueError(f"at least {MIN_SEEDS} random-entry seeds are needed, not {spec.seeds}")
    if spec.horizon_days < 2:
        raise ValueError("horizon_days must be at least 2")
    changes: dict = {}
    for name in ("risk_usd", "contracts", "target_r", "max_trades", "profit_stop", "dll_on", "consistency",
                 "session_arm"):
        changes[name] = tuple(dict.fromkeys(getattr(spec, name)))
    sizing, other = ("risk_usd", "contracts") if strategy.sizing == "risk" else ("contracts", "risk_usd")
    if changes[other]:
        raise ValueError(f"{strategy.id} is swept on {sizing}, not {other}")
    if not changes[sizing]:
        raise ValueError(f"{strategy.id} needs at least one value of {sizing}")
    _positive(sizing, changes[sizing], integer=sizing == "contracts")
    if "target_r" in strategy.dimensions:
        if not changes["target_r"]:
            raise ValueError(f"{strategy.id} needs at least one target_r")
        _positive("target_r", changes["target_r"])
    else:
        changes["target_r"] = ()
    if "max_trades" in strategy.dimensions:
        changes["max_trades"] = changes["max_trades"] or (1,)
        changes["profit_stop"] = changes["profit_stop"] or (None,)
        _positive("max_trades", changes["max_trades"], integer=True)
        _positive("profit_stop", [v for v in changes["profit_stop"] if v is not None])
    else:
        changes["max_trades"] = changes["profit_stop"] = ()
    if "session_arm" in strategy.dimensions:
        changes["session_arm"] = changes["session_arm"] or (SESSION_ARMS[0],)
        if not set(changes["session_arm"]) <= set(SESSION_ARMS):
            raise ValueError(f"session_arm must be among {SESSION_ARMS}")
    else:
        changes["session_arm"] = ()
    if not changes["dll_on"] or not changes["consistency"]:
        raise ValueError("dll_on and consistency need at least one value")
    if not all(isinstance(v, bool) for v in changes["dll_on"]):
        raise ValueError("dll_on must hold true/false")
    if not all(v in (0.5, 0.55) for v in changes["consistency"]):
        raise ValueError("consistency must be 0.50 or 0.55")
    out = dataclasses.replace(spec, **changes)
    n = len(configs(out))
    if n > MAX_CONFIGS:
        raise ValueError(f"{n} configs is over the cap of {MAX_CONFIGS}")
    return out


def configs(spec: GridSpec) -> list[Config]:
    """Every config of a validated spec, in a fixed order (E2's for session_open)."""
    none = (None,)
    return [
        Config(risk, contracts, target, trades, stop, dll, consistency, arm)
        for risk, contracts, target, trades, stop, dll, consistency, arm in product(
            spec.risk_usd or none, spec.contracts or none, spec.target_r or none, spec.max_trades or none,
            spec.profit_stop or none, spec.dll_on, spec.consistency, spec.session_arm or none,
        )
    ]


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))
