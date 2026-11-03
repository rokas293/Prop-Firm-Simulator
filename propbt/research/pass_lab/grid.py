"""The pre-registered E2 grid (docs/experiments/E2_prereg.md section 4), risk-based sizing, and the
parity sample (section 8). Editing a value here after Commit A breaks the pre-registration."""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from itertools import product
from typing import List, Optional, Tuple

from propbt.config import PropRulesConfig

INSTRUMENTS = ("MNQ", "MES")
RISK_USD = (250, 500, 750, 1000, 1500)
TARGET_R = (1.0, 1.5, 2.0, 3.0)
MAX_TRADES_PER_DAY = (1, 2)
PROFIT_STOP_USD: Tuple[Optional[float], ...] = (None, 1500.0)
DLL_ON = (True, False)
CONSISTENCY_PCT = (0.50, 0.55)
SESSION_ARMS = ("first_signal", "ny_only")

NULL_SEEDS = tuple(range(20))
NOMINAL_CONFIGS_PER_INSTRUMENT = 640

STRATEGY_SESSION_OPEN = "A"
STRATEGY_NULL = "B"
STRATEGY_FILTERED = "C"      # after E1: the session-open strategy filtered to E1's top bucket. Stub only.


@dataclass(frozen=True)
class PassLabConfig:
    risk_usd: int
    target_r: float
    max_trades: int
    profit_stop: Optional[float]
    dll_on: bool
    consistency: float
    session_arm: str

    @property
    def id(self) -> str:
        stop = "none" if self.profit_stop is None else f"{self.profit_stop:g}"
        return (f"r{self.risk_usd}_t{self.target_r:g}_m{self.max_trades}_ps{stop}"
                f"_dll{'on' if self.dll_on else 'off'}_c{round(self.consistency * 100)}_{self.session_arm}")


def all_configs() -> List[PassLabConfig]:
    return [
        PassLabConfig(*values)
        for values in product(RISK_USD, TARGET_R, MAX_TRADES_PER_DAY, PROFIT_STOP_USD, DLL_ON, CONSISTENCY_PCT, SESSION_ARMS)
    ]


@dataclass(frozen=True)
class Size:
    contracts: int
    cap_binds: bool          # the risk asked for more contracts than the cap allows
    floor_overshoots: bool   # the risk could not buy one contract; one is traded anyway


def size_for(risk_usd: float, sl_points: float, point_value: float, max_contracts: int) -> Size:
    """floor(risk / (stop points x $ per point)), at least 1, at most the cap. Costs are not in the
    formula, so the realised loss on a stop is larger than `risk_usd`."""
    wanted = math.floor(risk_usd / (sl_points * point_value))
    return Size(
        contracts=min(max(wanted, 1), max_contracts),
        cap_binds=wanted > max_contracts,
        floor_overshoots=wanted < 1,
    )


def max_micros(rules: PropRulesConfig) -> int:
    """How many micros of one instrument the rule set allows (5.0 mini-equivalents / 0.1 = 50)."""
    return round(rules.max_open_contracts / rules.micro_weight)


def rules_for(config: PassLabConfig, base: PropRulesConfig) -> PropRulesConfig:
    """The live Topstep rule set with this config's two rule choices applied."""
    return dataclasses.replace(
        base,
        consistency_max_pct=config.consistency,
        daily_loss_limit=base.daily_loss_limit if config.dll_on else None,
    )


# ---------------------------------------------------------------------------
# parity sample
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ParityCase:
    symbol: str
    strategy: str
    null_seed: Optional[int]
    config: PassLabConfig


def _case(symbol, strategy, seed, risk, target, trades, stop, dll, consistency, arm) -> ParityCase:
    return ParityCase(symbol, strategy, seed, PassLabConfig(risk, target, trades, stop, dll, consistency, arm))


PARITY_CASES: Tuple[ParityCase, ...] = (
    _case("MNQ", "A", None, 250, 3.0, 2, None, True, 0.55, "first_signal"),     # long runs, timeouts
    _case("MNQ", "A", None, 1000, 1.0, 1, None, True, 0.55, "first_signal"),    # the DLL fires before the stop
    _case("MNQ", "B", 3, 1500, 1.5, 2, 1500.0, False, 0.50, "first_signal"),    # cap on both legs, profit stop
    _case("MNQ", "A", None, 750, 2.0, 2, 1500.0, True, 0.55, "ny_only"),
    _case("MNQ", "B", 11, 500, 3.0, 1, None, False, 0.55, "ny_only"),
    _case("MNQ", "A", None, 1000, 3.0, 2, 1500.0, False, 0.50, "first_signal"), # one win breaks consistency
    _case("MES", "A", None, 250, 1.0, 2, None, True, 0.50, "first_signal"),
    _case("MES", "B", 7, 1000, 2.0, 2, 1500.0, True, 0.55, "first_signal"),
    _case("MES", "A", None, 1500, 3.0, 1, None, False, 0.55, "first_signal"),
    _case("MES", "A", None, 500, 1.5, 2, None, False, 0.55, "ny_only"),
    _case("MES", "B", 15, 1500, 1.0, 2, 1500.0, True, 0.50, "ny_only"),
    _case("MES", "A", None, 750, 3.0, 2, 1500.0, False, 0.55, "first_signal"),
)

PARITY_STARTS_TOTAL = 50
PARITY_STARTS_STAGE_1 = 10


def parity_start_indices(n_starts: int) -> List[int]:
    """Evenly spaced positions in the start-date list, the same for every case."""
    last = n_starts - 1
    return [round(i * last / (PARITY_STARTS_TOTAL - 1)) for i in range(PARITY_STARTS_TOTAL)]


def parity_stage_1_indices(n_starts: int) -> List[int]:
    """Stage 1 is every 5th of the 50, so it spans the whole period."""
    return parity_start_indices(n_starts)[:: PARITY_STARTS_TOTAL // PARITY_STARTS_STAGE_1]
