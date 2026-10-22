"""Which account-judging convention an engine run follows (R1, FXR_V2_SPEC.md section 8).

v1 -- the convention every run up to G10c was recorded under: the account is observed
at each bar's CLOSE and a forced flatten fills at the bar's close. It is frozen: a run
whose trades were journaled under it must rebuild to the same trades.

v2 -- R1 "engine realism": the account is observed at each bar's worst point (every open
position at its adverse extreme, summed), so a max-loss breach or a daily lock that the bar
touched is seen even if the bar closed back above it; and a forced flatten fills at the
WORSE of the bar's close and the price at which the threshold was crossed (plus the
engine's adverse slippage), so it is never more favourable than a real liquidation.

v3 -- R2 "Topstep parameters": v2, plus the position cap counted in mini-equivalents (a micro
weighs the rule set's `micro_weight`, 0.1 for Topstep: "5 minis or 50 micros", 10:1) instead of a flat
count of contracts. The remaining R2 changes (consistency 55%, the optional daily loss limit) are rule
VALUES in prop_rules.yaml, which a stored session carries with itself; this is the one that is engine
behaviour, so v1/v2 runs (and a session saved under them) keep counting contracts as they always did.

Holding (flat by 16:10 ET) is not part of this object: it is rule-set configuration
(`PropRulesConfig.no_overnight / close_time`), the same switch the manual preset uses.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EngineConvention:
    worst_point: bool = False       # tracker sees the bar's adverse (and, for a trailing floor, favourable) extreme
    flatten_worse_of: bool = False  # forced flatten at the worse of the bar close and the crossing price
    mini_equivalent_cap: bool = False  # R2: the position cap weighs a micro at the rule set's micro_weight

    @property
    def version(self) -> int:
        if self.mini_equivalent_cap:
            return 3
        return 2 if (self.worst_point or self.flatten_worse_of) else 1


V1 = EngineConvention()
V2 = EngineConvention(worst_point=True, flatten_worse_of=True)
V3 = EngineConvention(worst_point=True, flatten_worse_of=True, mini_equivalent_cap=True)
