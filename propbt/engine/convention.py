"""Which account-judging convention an engine run follows (R1, FXR_V2_SPEC.md section 8).

v1 -- the convention every run up to G10c was recorded under: the account is observed
at each bar's CLOSE and a forced flatten fills at the bar's close. It is frozen: a run
whose trades were journaled under it must rebuild to the same trades.

v2 -- R1 "engine realism": the account is observed at each bar's worst point (every open
position at its adverse extreme, summed), so a max-loss breach or a daily lock that the bar
touched is seen even if the bar closed back above it; and a forced flatten fills at the
WORSE of the bar's close and the price at which the threshold was crossed (plus the
engine's adverse slippage), so it is never more favourable than a real liquidation.

Holding (flat by 16:10 ET) is not part of this object: it is rule-set configuration
(`PropRulesConfig.no_overnight / close_time`), the same switch the manual preset uses.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EngineConvention:
    worst_point: bool = False       # tracker sees the bar's adverse (and, for a trailing floor, favourable) extreme
    flatten_worse_of: bool = False  # forced flatten at the worse of the bar close and the crossing price

    @property
    def version(self) -> int:
        return 2 if (self.worst_point or self.flatten_worse_of) else 1


V1 = EngineConvention()
V2 = EngineConvention(worst_point=True, flatten_worse_of=True)
