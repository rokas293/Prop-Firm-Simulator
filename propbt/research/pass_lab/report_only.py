"""The report-only runs of docs/experiments/E2_prereg.md Amendment 2: direction-structure placebos (item 1), the gross-R
test (item 2) and the cost-stress terms (item 3). Nothing here enters the ranking, de-duplication, benchmark or
evidence rule, and it only ever passes data to the frozen simulator: `fastsim.py` is not edited.
"""
from __future__ import annotations

import dataclasses
from typing import Dict, List, Sequence, Tuple

import numpy as np
from numba import njit

from propbt.config import ContractSpec, PropRulesConfig
from propbt.research.pass_lab.fastsim import (
    STATUS_PASSED, Market, arm_signals, make_terms, null_sides, run_signals, simulate,
)
from propbt.research.pass_lab.grid import NULL_SEEDS, TARGET_R, PassLabConfig, max_micros, rules_for
from propbt.research.pass_lab.stats import BOOTSTRAP_RESAMPLES, block_weights, ci

Signals = Dict[str, np.ndarray]

ROTATION_SHIFTS: Tuple[int, ...] = tuple(60 + round(k * 719 / 19) for k in range(20))
ANTI_A_ROW = len(ROTATION_SHIFTS)

LABEL_NOT_ABOVE = "not distinguishable from A's own direction structure (does not exceed its 20 within-class rotation placebos)"
LABEL_ABOVE = "above its 20 within-class rotation placebos; report-only, not evidence"
HEADLINE_NOT_ABOVE = "; not distinguishable from A's own direction structure"

STRESS_SLIPPAGE_TICKS = 2
STRESS_COMMISSION_ADD = 0.50

GROSS_PRIMARY_BLOCK = 20
GROSS_BLOCKS = (GROSS_PRIMARY_BLOCK, 5, 60)
GROSS_SIGNAL_SETS = (("all", "first_signal"), ("ny", "ny_only"))


# ---- item 1: placebos ---------------------------------------------------------------------------------------------

def signal_classes(signals: Signals, session: np.ndarray) -> np.ndarray:
    """One id per (leg, session) pair."""
    return signals["leg"].astype(np.int64) * 16 + session[signals["bar_i"]].astype(np.int64)


def rotated_sides(signals: Signals, session: np.ndarray, day_i: np.ndarray, shift: int) -> np.ndarray:
    """A's directions rotated within each class: position j takes position (j + o_s) mod N, where o_s counts the
    class's signals in the first `shift` trading days. `day_i` is each signal's position in the trading-day list."""
    classes = signal_classes(signals, session)
    side = signals["side"]
    out = side.copy()
    for cls in np.unique(classes):
        members = np.flatnonzero(classes == cls)
        offset = int((day_i[members] < shift).sum())
        out[members] = side[members[(np.arange(len(members)) + offset) % len(members)]]
    return out


def placebo_signal_sets(signals: Signals, session: np.ndarray, day_i: np.ndarray) -> List[Signals]:
    """21 copies of the signals with only `side` changed: the 20 rotations, then anti-A."""
    sets = [{**signals, "side": rotated_sides(signals, session, day_i, shift)} for shift in ROTATION_SHIFTS]
    sets.append({**signals, "side": (-signals["side"]).astype(signals["side"].dtype)})
    return sets


def placebo_arms(signals: Signals, market: Market, day_i: np.ndarray) -> List[Dict[str, Signals]]:
    """The same rotated directions serve both arms."""
    return [
        {arm: arm_signals(one, market.session, arm) for arm in ("first_signal", "ny_only")}
        for one in placebo_signal_sets(signals, market.session, day_i)
    ]


def run_placebos(
    market: Market, arms: Sequence[Dict[str, Signals]], config: PassLabConfig, spec: ContractSpec, rules: PropRulesConfig,
    slippage: int, first_bars: np.ndarray, end_bars: np.ndarray,
) -> np.ndarray:
    """(21, starts) of attempt statuses. A null seed of None means "use this `side`", so the frozen simulator runs as is."""
    terms = make_terms(config, rules, spec, slippage)
    cap = max_micros(rules_for(config, rules))
    status = np.zeros((len(arms), len(first_bars)), dtype=np.int8)
    for r, by_arm in enumerate(arms):
        run = run_signals(by_arm[config.session_arm], config, spec, cap, None)
        status[r] = simulate(market, run, terms, first_bars, end_bars)["status"]
    return status


def placebo_fields(status: np.ndarray, null_pass_rate: float) -> dict:
    """One config's placebo gaps, against the same mean of the 20 coin-flip seeds as strategy A's gap."""
    gaps = (status == STATUS_PASSED).mean(axis=1) - null_pass_rate
    rotations = gaps[:ANTI_A_ROW]
    return {
        "placebo_gap_range": [float(rotations.min()), float(rotations.max())],
        "anti_a_gap": float(gaps[ANTI_A_ROW]),
        "_rotation_gaps": rotations.tolist(),
    }


def placebo_summary(a_largest_gap: float, rotation_gaps: np.ndarray, anti_a_gaps: np.ndarray) -> dict:
    """One instrument: (distinct configs, 20) of rotation gaps give 20 values, each a rotation's largest gap. Anti-A is
    a sign check and is not one of them."""
    values = rotation_gaps.max(axis=0)
    above = bool(a_largest_gap > values.max())
    return {
        "rotation_values": values.tolist(),
        "largest_rotation": float(values.max()),
        "a_largest_gap": float(a_largest_gap),
        "a_rank": int((values > a_largest_gap).sum()) + 1,
        "above_rotations": above,
        "label": LABEL_ABOVE if above else LABEL_NOT_ABOVE,
        "anti_a_largest": float(anti_a_gaps.max()),
    }


# ---- item 3: stress terms -----------------------------------------------------------------------------------------

def stressed_rules(rules: PropRulesConfig) -> PropRulesConfig:
    return dataclasses.replace(rules, commissions={k: v + STRESS_COMMISSION_ADD for k, v in rules.commissions.items()})


# ---- item 2: gross R ----------------------------------------------------------------------------------------------

@njit(cache=True)
def _signal_trades(o, h, l, c, flat_before, flat_end, entry_refused, decision_blocked, sig_bar, sig_sl, target_r, r_out, exit_out):
    """Each signal traded alone at one contract with no costs, once long (column 0) and once short (column 1), by the
    same fill rules as `fastsim._attempt`. `exit_out` is the exit bar, or -1 if no entry filled."""
    n_bars = len(o)
    for s in range(len(sig_bar)):
        bar = sig_bar[s]
        e = bar + 1
        for column in range(2):
            r_out[s, column] = 0.0
            exit_out[s, column] = -1
            if decision_blocked[bar] or e >= n_bars or flat_before[e] or entry_refused[e]:
                continue
            sign = 1 if column == 0 else -1
            entry = o[e]
            stop = entry - sign * sig_sl[s]
            target = entry + sign * sig_sl[s] * target_r
            k = e
            while True:
                if k > e and flat_before[k]:
                    price = c[k - 1]
                    break
                hit_stop = (sign == 1 and l[k] <= stop) or (sign == -1 and h[k] >= stop)
                hit_target = (sign == 1 and h[k] >= target) or (sign == -1 and l[k] <= target)
                if hit_stop:
                    price = stop
                    break
                if hit_target:
                    price = target
                    break
                if flat_end[k] or k == n_bars - 1:
                    price = c[k]
                    break
                k += 1
            r_out[s, column] = sign * (price - entry) / sig_sl[s]
            exit_out[s, column] = k


@njit(cache=True)
def _taken(sig_bar, side, exit_out, used):
    """Entry rule 1 on top: a signal is dropped while a position is open. A signal on the exit bar itself is free,
    because exits are processed before the strategy is called."""
    free_from = -1
    for s in range(len(sig_bar)):
        used[s] = False
        if sig_bar[s] < free_from:
            continue
        exit_bar = exit_out[s, 0 if side[s] > 0 else 1]
        if exit_bar < 0:
            continue
        used[s] = True
        free_from = exit_bar


def signal_trades(market: Market, signals: Signals, target_r: float) -> Tuple[np.ndarray, np.ndarray]:
    n = len(signals["bar_i"])
    r_out = np.zeros((n, 2), dtype=np.float64)
    exit_out = np.zeros((n, 2), dtype=np.int64)
    _signal_trades(market.open, market.high, market.low, market.close, market.flat_before, market.flat_end, market.entry_refused,
                   market.decision_blocked, signals["bar_i"].astype(np.int64), signals["sl_points"], float(target_r), r_out, exit_out)
    return r_out, exit_out


def taken_mask(signals: Signals, side: np.ndarray, exit_out: np.ndarray) -> np.ndarray:
    used = np.zeros(len(side), dtype=np.bool_)
    _taken(signals["bar_i"].astype(np.int64), side, exit_out, used)
    return used


def _interval(r: np.ndarray, used: np.ndarray, day_i: np.ndarray, n_days: int, weights: Dict[int, np.ndarray], primary: int) -> dict:
    """A's mean gross R minus the mean of the seeds' means. Row 0 of `r` and `used` is A. Whole days are resampled: each
    resample's mean is its summed R over its summed count, with the same indices for every run."""
    runs = r.shape[0]
    sums = np.zeros((runs, n_days), dtype=np.float64)
    counts = np.zeros((runs, n_days), dtype=np.float64)
    for run in range(runs):
        mask = used[run]
        sums[run] = np.bincount(day_i[mask], weights=r[run][mask], minlength=n_days)
        counts[run] = np.bincount(day_i[mask], minlength=n_days)
    totals = counts.sum(axis=1)
    means = np.divide(sums.sum(axis=1), totals, out=np.zeros(runs), where=totals > 0)
    intervals = {}
    for block, w in weights.items():
        s, c = w.dot(sums.T), w.dot(counts.T)
        sampled = np.divide(s, c, out=np.zeros_like(s, dtype=np.float64), where=c > 0)
        intervals[f"L{block}"] = list(ci(sampled[:, 0] - sampled[:, 1:].mean(axis=1)))
    return {
        "n_a": int(totals[0]),
        "n_null_mean": float(totals[1:].mean()),
        "a_mean_r": float(means[0]),
        "null_mean_r": float(means[1:].mean()),
        "diff": float(means[0] - means[1:].mean()),
        "ci": intervals,
        "primary_block": primary,
        "seed_mean_range": [float(means[1:].min()), float(means[1:].max())],
    }


def gross_r_summary(
    market: Market, wall_day: np.ndarray, signals: Signals, day_ordinals: np.ndarray, targets: Sequence[float] = TARGET_R,
    seeds: Sequence[int] = NULL_SEEDS, blocks: Sequence[int] = GROSS_BLOCKS, resamples: int = BOOTSTRAP_RESAMPLES,
) -> List[dict]:
    """Item 2's table for one instrument: per signal (primary, paired) and per taken trade, on both signal sets."""
    n_days = len(day_ordinals)
    weights = {block: block_weights(n_days, block, resamples=resamples) for block in blocks}
    rows = []
    for set_name, arm in GROSS_SIGNAL_SETS:
        chosen = arm_signals(signals, market.session, arm)
        day_i = np.searchsorted(day_ordinals, wall_day[chosen["bar_i"]])
        ts = chosen["ts_ns"]
        sides = np.vstack([chosen["side"], *[null_sides(seed, ts) for seed in seeds]])
        for target in targets:
            r_out, exit_out = signal_trades(market, chosen, target)
            columns = np.where(sides > 0, 0, 1)
            positions = np.arange(sides.shape[1])
            r = r_out[positions, columns]
            filled = exit_out[positions, columns] >= 0
            taken = np.vstack([taken_mask(chosen, sides[run], exit_out) for run in range(sides.shape[0])])
            rows.append({
                "signal_set": set_name, "target_r": float(target),
                "per_signal": _interval(r, filled, day_i, n_days, weights, blocks[0]),
                "per_trade": _interval(r, taken, day_i, n_days, weights, blocks[0]),
            })
    return rows
