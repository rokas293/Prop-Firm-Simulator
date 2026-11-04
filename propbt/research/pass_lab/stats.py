"""E2's per-config statistics (docs/experiments/E2_prereg.md sections 7 and 9). Pure numpy over per-start outcomes:
nothing here reads bars or knows how an attempt was simulated.
"""
from __future__ import annotations

import hashlib
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from propbt.research.pass_lab.fastsim import EV_DLL_LOCK, EV_TARGET_HIT, STATUS_FAILED, STATUS_INCOMPLETE, STATUS_PASSED

BOOTSTRAP_RESAMPLES = 2000
BOOTSTRAP_SEED = 2
BLOCK_PRIMARY = 60
BLOCK_SENSITIVITY = (20, 120)
MAX_ACCOUNTS = 10
FIXED_SET_STARTS = 239     # start index <= 238: 9 accounts use at most 540 days, so the 10th still has a start


def block_weights(n: int, block: int, resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> np.ndarray:
    """Moving-block bootstrap as a weights matrix: (resamples, n), how often each start was drawn. Blocks are
    drawn until n starts are reached, and the last block is cut to fit. The same seed gives the same
    resamples for every config and seed of an instrument, which is what pairs the gap."""
    rng = np.random.default_rng(seed)
    n_blocks = int(np.ceil(n / block))
    weights = np.zeros((resamples, n), dtype=np.int32)
    firsts = rng.integers(0, n - block + 1, size=(resamples, n_blocks))
    for r in range(resamples):
        taken = 0
        for first in firsts[r]:
            length = min(block, n - taken)
            weights[r, first: first + length] += 1
            taken += length
    return weights


def pass_rate_samples(passes: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """(resamples, runs) of bootstrap pass rates from (runs, starts) booleans."""
    return weights.dot(passes.T.astype(np.int32)) / weights.shape[1]


def ci(samples: np.ndarray) -> Tuple[float, float]:
    low, high = np.percentile(samples, [2.5, 97.5])
    return float(low), float(high)


def gap_samples(passes_a: np.ndarray, passes_null: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """Strategy minus the mean of the seeds, per resample. Seeds are fixed; only start dates are resampled."""
    a = pass_rate_samples(passes_a[np.newaxis, :], weights)[:, 0]
    return a - pass_rate_samples(passes_null, weights).mean(axis=1)


def accounts_per_pass(rate: float) -> Optional[float]:
    return None if rate <= 0 else 1.0 / rate


def percentile_or_none(values: np.ndarray, q: float) -> Optional[float]:
    return None if len(values) == 0 else float(np.percentile(values, q))


def fail_split(status: np.ndarray, events: np.ndarray) -> Dict[str, float]:
    """Shares of all attempts. `timeout_target_hit` is the part of `timeout` that hit the target and never met the
    consistency line."""
    n = len(status)
    failed = status == STATUS_FAILED
    locked = (events & EV_DLL_LOCK) != 0
    timeout = status == STATUS_INCOMPLETE
    return {
        "passed": float((status == STATUS_PASSED).sum() / n),
        "mll": float((failed & ~locked).sum() / n),
        "dll_dead": float((failed & locked).sum() / n),
        "timeout": float(timeout.sum() / n),
        "timeout_target_hit": float((timeout & ((events & EV_TARGET_HIT) != 0)).sum() / n),
    }


def chained_accounts(passed: np.ndarray, end_i: np.ndarray, k_max: int = MAX_ACCOUNTS) -> Dict[str, List[Optional[float]]]:
    """P(at least one pass within k accounts), chained: from start s, the next account starts on the start after
    this one ends (`end_i[s]` is its last start-index position). An account can only start on a listed start,
    so every account's outcome is fully observed, and a chain stops when its next start is past the list.

    `kaplan_meier` (primary) uses every start: hazard at account j = passes among chains reaching account j.
    `fixed_set` (check) uses the first FIXED_SET_STARTS starts, whose chains cannot run out by k_max whatever happens.
    """
    n = len(passed)
    at_risk = np.zeros(k_max, dtype=np.int64)
    passes_at = np.zeros(k_max, dtype=np.int64)
    fixed_pass_by = np.zeros(k_max, dtype=np.int64)
    n_fixed = min(FIXED_SET_STARTS, n)
    for s in range(n):
        i = s
        for j in range(k_max):
            if i >= n:
                break
            at_risk[j] += 1
            if passed[i]:
                passes_at[j] += 1
                if s < n_fixed:
                    fixed_pass_by[j] += 1
                break
            i = int(end_i[i]) + 1
    survive = 1.0
    km: List[Optional[float]] = []
    for j in range(k_max):
        if at_risk[j] == 0:
            km.append(None)
            continue
        survive *= 1.0 - passes_at[j] / at_risk[j]
        km.append(float(1.0 - survive))
    fixed = np.cumsum(fixed_pass_by) / n_fixed if n_fixed else np.zeros(k_max)
    return {"kaplan_meier": km, "fixed_set": [float(v) for v in fixed], "at_risk": [int(v) for v in at_risk]}


def independent_curve(rate: float, k_max: int = MAX_ACCOUNTS) -> List[float]:
    """The reference line: it assumes accounts are independent, which overstates when losses cluster."""
    return [float(1.0 - (1.0 - rate) ** k) for k in range(1, k_max + 1)]


def outcome_digest(status: np.ndarray, end_i: np.ndarray, n_fills: np.ndarray, balance: np.ndarray) -> bytes:
    """A run's per-start outcome vector, for finding configs that are the same experiment."""
    h = hashlib.sha1()
    for values in (status.astype(np.int8), end_i.astype(np.int32), n_fills.astype(np.int32), np.round(balance, 2)):
        h.update(values.tobytes())
    return h.digest()


def joint_digest(run_digests: Iterable[bytes]) -> str:
    """Strategy A and all seeds together: configs are the same only if every run is."""
    h = hashlib.sha1()
    for digest in run_digests:
        h.update(digest)
    return h.hexdigest()


def selection_benchmark(null_rates: np.ndarray) -> np.ndarray:
    """(distinct configs, seeds) of pass rates -> each seed's best gap against the mean of the other seeds."""
    n_seeds = null_rates.shape[1]
    others = (null_rates.sum(axis=1, keepdims=True) - null_rates) / (n_seeds - 1)
    return (null_rates - others).max(axis=0)


def evidence(gap: float, gap_ci_low: float, benchmark: np.ndarray) -> bool:
    """Section 9: the L = 60 CI excludes zero on the positive side AND the point gap beats every benchmark value."""
    return gap_ci_low > 0 and gap > float(benchmark.max())


BILLING_INTERVAL_DAYS = 30
ZERO_SPREAD = 1e-12         # pass rates differ by at least 1/779, so anything this small is rounding on identical seeds


def billing_periods(start_ordinals: np.ndarray, last_ordinals: np.ndarray) -> np.ndarray:
    """Amendment 2 item 3: a subscription rebills every 30 days from sign-up, so a same-day failure is one period."""
    return 1 + (last_ordinals - start_ordinals) // BILLING_INTERVAL_DAYS


def periods_per_pass(periods: np.ndarray, passed: np.ndarray) -> Optional[float]:
    passes = int(passed.sum())
    return None if passes == 0 else float(periods.sum() / passes)


def studentized_gaps(rate_a: np.ndarray, null_rates: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Amendment 2 item 4. (configs,) and (configs, seeds) of pass rates -> A's t and each seed's t, NaN where undefined.
    A seed is left out of its own mean and spread, so that its t is not capped."""
    n_seeds = null_rates.shape[1]
    spread = null_rates.std(axis=1, ddof=1)
    defined = spread > ZERO_SPREAD
    t_a = np.full(len(rate_a), np.nan)
    t_a[defined] = (rate_a[defined] - null_rates[defined].mean(axis=1)) / spread[defined]
    t_seed = np.full(null_rates.shape, np.nan)
    for s in range(n_seeds):
        others = np.delete(null_rates, s, axis=1)
        others_spread = others.std(axis=1, ddof=1)
        ok = others_spread > ZERO_SPREAD
        t_seed[ok, s] = (null_rates[ok, s] - others[ok].mean(axis=1)) / others_spread[ok]
    return t_a, t_seed


def max_t_summary(rate_a: np.ndarray, null_rates: np.ndarray) -> dict:
    """Descriptive only, over one instrument's distinct configs. It is outside the evidence rule."""
    t_a, t_seed = studentized_gaps(rate_a, null_rates)
    zero_spread = null_rates.std(axis=1, ddof=1) <= ZERO_SPREAD
    seed_largest = [None if np.isnan(t_seed[:, s]).all() else float(np.nanmax(t_seed[:, s])) for s in range(t_seed.shape[1])]
    a_largest = None if np.isnan(t_a).all() else float(np.nanmax(t_a))
    return {
        "a_largest": a_largest,
        "seed_largest": seed_largest,
        "a_rank": None if a_largest is None else 1 + sum(v is not None and v > a_largest for v in seed_largest),
        "zero_spread_configs": int(zero_spread.sum()),
        "zero_spread_a_above": int((rate_a[zero_spread] > null_rates[zero_spread].mean(axis=1)).sum()),
        "seed_undefined_cells": int(np.isnan(t_seed[~zero_spread]).sum()),
    }


def neighbour_keys(risks: Sequence[int], targets: Sequence[float], risk: int, target: float) -> List[Tuple[int, float]]:
    """The adjacent risk and target values of one config, all else equal."""
    out = []
    r, t = list(risks).index(risk), list(targets).index(target)
    if r > 0:
        out.append((risks[r - 1], target))
    if r + 1 < len(risks):
        out.append((risks[r + 1], target))
    if t > 0:
        out.append((risk, targets[t - 1]))
    if t + 1 < len(targets):
        out.append((risk, targets[t + 1]))
    return out
