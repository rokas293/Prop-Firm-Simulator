"""Turn the grid's per-config files into the one results file the backend serves (reports/E2/results/pass_lab.json).
Everything a reader sees is computed here, by the rules in docs/experiments/E2_prereg.md sections 7 and 9.

Usage (repo root):  python -m propbt.research.pass_lab.aggregate
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from propbt.config import load_prop_rules
from propbt.engine.convention import V3
from propbt.research.pass_lab.cache import E2_DIR, load_arrays, load_merged
from propbt.research.pass_lab.fastsim import (
    EV_PHANTOM_CROSSED, EV_PHANTOM_TRADE, EV_STALE_EOD, STATUS_FAILED, STATUS_PASSED,
)
from propbt.research.pass_lab.freeze import MANIFEST_PATH, require_frozen
from propbt.research.pass_lab.grid import INSTRUMENTS, RISK_USD, TARGET_R, PassLabConfig, all_configs
from propbt.research.pass_lab.run_grid import config_path
from propbt.research.pass_lab.stats import (
    BLOCK_PRIMARY, BLOCK_SENSITIVITY, MAX_ACCOUNTS, accounts_per_pass, block_weights, chained_accounts, ci, evidence,
    fail_split, gap_samples, independent_curve, neighbour_keys, pass_rate_samples, percentile_or_none,
    selection_benchmark,
)

RESULTS_PATH = E2_DIR / "results" / "pass_lab.json"
CAVEAT = "best of 640 configs, in-sample: optimistic until OOS confirms."
FAIL_KEYS = ("passed", "mll", "dll_dead", "timeout", "timeout_target_hit")
SESSION_NAMES = ("globex_reopen", "asia", "london", "ny")


def _mean_curve(curves: Sequence[List[Optional[float]]]) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    for k in range(len(curves[0])):
        values = [c[k] for c in curves if c[k] is not None]
        out.append(float(np.mean(values)) if values else None)
    return out


def _median_attempt(positions: np.ndarray, days: np.ndarray) -> Optional[int]:
    """The attempt with the median duration, earliest on ties: the deterministic sample to open in replay."""
    if len(positions) == 0:
        return None
    middle = np.sort(days)[len(days) // 2]
    return int(positions[np.flatnonzero(days == middle)[0]])


def summarize_config(arrays: Dict[str, np.ndarray], start_dates: Sequence[dt.date], weights: Dict[int, np.ndarray]) -> dict:
    """One config on one instrument. Row 0 of `arrays` is strategy A, the rest are the null seeds."""
    status, end_pos, entries, events = arrays["status"], arrays["end_pos"], arrays["n_entries"], arrays["events"]
    n = status.shape[1]
    positions = np.arange(n)
    passes = status == STATUS_PASSED
    a, nulls = passes[0], passes[1:]
    days = end_pos - positions + 1

    rate_a = float(a.mean())
    null_rates = nulls.mean(axis=1)
    rate_null = float(null_rates.mean())
    gap = rate_a - rate_null
    gap_cis = {f"L{block}": ci(gap_samples(a, nulls, w)) for block, w in weights.items()}
    primary = weights[BLOCK_PRIMARY]

    def duration_stats(mask: np.ndarray, d: np.ndarray, t: np.ndarray) -> dict:
        passed_days, passed_trades = d[mask], t[mask]
        return {
            "median_days": percentile_or_none(passed_days, 50), "p90_days": percentile_or_none(passed_days, 90),
            "median_trades": percentile_or_none(passed_trades, 50), "p90_trades": percentile_or_none(passed_trades, 90),
        }

    days_hist_a = np.bincount(days[0][a], minlength=61)[1:61].tolist() if a.any() else [0] * 60
    null_passed_days = days[1:][nulls]
    days_hist_null = (np.bincount(null_passed_days, minlength=61)[1:61] / nulls.shape[0]).tolist() if nulls.any() else [0.0] * 60

    fail_a = fail_split(status[0], events[0])
    fail_nulls = [fail_split(status[r], events[r]) for r in range(1, status.shape[0])]
    chain_a = chained_accounts(a, end_pos[0])
    chain_nulls = [chained_accounts(passes[r], end_pos[r]) for r in range(1, status.shape[0])]

    entries_a = int(entries[0].sum())
    all_entries = int(entries.sum())
    years = np.array([d.year for d in start_dates])
    by_year = {
        str(int(year)): float(a[years == year].mean() - nulls[:, years == year].mean())
        for year in np.unique(years)
    }

    failed_a = status[0] == STATUS_FAILED
    sample_passed = _median_attempt(positions[a], days[0][a])
    sample_failed = _median_attempt(positions[failed_a], days[0][failed_a])

    return {
        "pass_rate": rate_a,
        "pass_rate_ci": ci(pass_rate_samples(a[np.newaxis, :], primary)[:, 0]),
        "null_pass_rate": rate_null,
        "null_pass_rate_ci": ci(pass_rate_samples(nulls, primary).mean(axis=1)),
        "null_seed_range": (float(null_rates.min()), float(null_rates.max())),
        "gap": gap,
        "gap_ci": gap_cis,
        "accounts_per_pass": accounts_per_pass(rate_a),
        "null_accounts_per_pass": accounts_per_pass(rate_null),
        "to_pass": duration_stats(a, days[0], entries[0]),
        "null_to_pass": duration_stats(nulls, days[1:], entries[1:]),
        "days_to_pass_hist": days_hist_a,
        "null_days_to_pass_hist": days_hist_null,
        "fail_split": fail_a,
        "null_fail_split": {k: float(np.mean([f[k] for f in fail_nulls])) for k in FAIL_KEYS},
        "accounts_curve": chain_a["kaplan_meier"],
        "accounts_curve_fixed_set": chain_a["fixed_set"],
        "accounts_curve_independent": independent_curve(rate_a),
        "null_accounts_curve": _mean_curve([c["kaplan_meier"] for c in chain_nulls]),
        "null_accounts_curve_fixed_set": _mean_curve([c["fixed_set"] for c in chain_nulls]),
        "null_accounts_curve_independent": independent_curve(rate_null),
        "gap_by_year": by_year,
        "long_fraction": None if entries_a == 0 else float(arrays["n_long"][0] / entries_a),
        "session_share": None if entries_a == 0 else {
            name: float(arrays["by_session"][0][i] / entries_a) for i, name in enumerate(SESSION_NAMES)
        },
        "null_session_share": None if all_entries == entries_a else {
            name: float(arrays["by_session"][1:, i].sum() / (all_entries - entries_a)) for i, name in enumerate(SESSION_NAMES)
        },
        "cap_bind_rate": None if all_entries == 0 else float(arrays["n_cap"].sum() / all_entries),
        "floor_overshoot_rate": None if all_entries == 0 else float(arrays["n_floor"].sum() / all_entries),
        "sample_start": {
            "passed": None if sample_passed is None else start_dates[sample_passed].isoformat(),
            "failed": None if sample_failed is None else start_dates[sample_failed].isoformat(),
        },
        "_touches": {
            "stale_eod": int(((events & EV_STALE_EOD) != 0).sum()),
            "phantom_crossed": int(((events & EV_PHANTOM_CROSSED) != 0).sum()),
            "phantom_trade": int(((events & EV_PHANTOM_TRADE) != 0).sum()),
            "attempts": int(status.size),
        },
        "_null_rates": null_rates.tolist(),
        "_joint": str(arrays["joint"]),
    }


def distinct_representatives(digests: Sequence[str]) -> Tuple[List[int], List[int], List[int]]:
    """(representative index per config, size of its class, the representatives), first in grid order."""
    first: Dict[str, int] = {}
    size: Dict[str, int] = defaultdict(int)
    for i, digest in enumerate(digests):
        first.setdefault(digest, i)
        size[digest] += 1
    reps = [first[d] for d in digests]
    return reps, [size[d] for d in digests], sorted(set(first.values()))


def _config_fields(config: PassLabConfig) -> dict:
    return {
        "id": config.id, "risk_usd": config.risk_usd, "target_r": config.target_r, "max_trades": config.max_trades,
        "profit_stop": config.profit_stop, "dll_on": config.dll_on, "consistency": config.consistency,
        "session_arm": config.session_arm,
    }


def _neighbours(rows_by_key: dict, config: PassLabConfig) -> List[dict]:
    out = []
    for risk, target in neighbour_keys(RISK_USD, TARGET_R, config.risk_usd, config.target_r):
        row = rows_by_key[(risk, target, config.max_trades, config.profit_stop, config.dll_on, config.consistency, config.session_arm)]
        out.append({"risk_usd": risk, "target_r": target, "gap": row["gap"]})
    return out


def summarize_instrument(symbol: str, configs: Sequence[PassLabConfig], rows: List[dict]) -> dict:
    digests = [r.pop("_joint") for r in rows]
    reps, sizes, distinct = distinct_representatives(digests)
    null_rates = np.array([rows[i]["_null_rates"] for i in distinct])
    benchmark = selection_benchmark(null_rates)
    touches: Dict[str, int] = defaultdict(int)
    for config, row, rep, size in zip(configs, rows, reps, sizes):
        for key, value in row.pop("_touches").items():
            touches[key] += value
        row.update(_config_fields(config))
        row["duplicate_of"] = None if rep == configs.index(config) else configs[rep].id
        row["duplicates"] = size
        row["evidence"] = evidence(row["gap"], row["gap_ci"][f"L{BLOCK_PRIMARY}"][0], benchmark)

    keyed = {(c.risk_usd, c.target_r, c.max_trades, c.profit_stop, c.dll_on, c.consistency, c.session_arm): r
             for c, r in zip(configs, rows)}
    ranked = sorted(distinct, key=lambda i: (-rows[i]["gap"], -rows[i]["gap_ci"][f"L{BLOCK_PRIMARY}"][0], i))
    top10 = []
    for i in ranked[:10]:
        top10.append({"id": rows[i]["id"], "neighbours": _neighbours(keyed, configs[i])})

    first_signal = [r for r in rows if r["session_arm"] == "first_signal" and r["session_share"] is not None]
    return {
        "symbol": symbol,
        "n_nominal": len(configs),
        "n_distinct": len(distinct),
        "benchmark": benchmark.tolist(),
        "largest_gap": rows[ranked[0]]["gap"],
        "largest_gap_id": rows[ranked[0]]["id"],
        "evidence_ids": [rows[i]["id"] for i in distinct if rows[i]["evidence"]],
        "top10": top10,
        "touches": dict(touches),
        "first_signal_session_share": {
            name: float(np.mean([r["session_share"][name] for r in first_signal])) for name in SESSION_NAMES
        } if first_signal else None,
        "floor_overshoot_max": max((r["floor_overshoot_rate"] or 0.0) for r in rows),
        "configs": rows,
        "_distinct": distinct,
    }


def pooled_summary(instruments: Dict[str, dict]) -> dict:
    """Section 9's pooled benchmark and the top-3 rule, across both instruments."""
    per_seed = []
    candidates = []
    for symbol, data in instruments.items():
        rows = data["configs"]
        distinct = data["_distinct"]
        null_rates = np.array([rows[i]["_null_rates"] for i in distinct])
        per_seed.append(selection_benchmark(null_rates))
        candidates += [(symbol, rows[i]) for i in distinct]
    pooled = np.max(np.vstack(per_seed), axis=0)
    ranked = sorted(candidates, key=lambda c: (-c[1]["gap"], -c[1]["gap_ci"][f"L{BLOCK_PRIMARY}"][0]))
    return {
        "benchmark": pooled.tolist(),
        "largest_gap": ranked[0][1]["gap"],
        "top3": [{"symbol": s, "id": r["id"], "gap": r["gap"], "gap_ci": r["gap_ci"][f"L{BLOCK_PRIMARY}"]} for s, r in ranked[:3]],
    }


def headline(instruments: Dict[str, dict]) -> str:
    qualifying = {s: d["evidence_ids"] for s, d in instruments.items() if d["evidence_ids"]}
    if not qualifying:
        return "No in-sample evidence that the strategy beats random entries at any tested sizing."
    parts = [f"{s}: {len(ids)} config(s)" for s, ids in qualifying.items()]
    scope = "" if len(qualifying) == len(instruments) else " (one instrument only)"
    return "In-sample evidence under the pre-registered rule, " + ", ".join(parts) + scope + ". Unproven until OOS confirms."


def results_document(instruments: Dict[str, dict], pooled: dict, head: str, commit: str, created_utc: str) -> dict:
    """The file the backend serves. `fixture.py` writes the same shape, plus `"synthetic": true`; a test pins the two."""
    return {
        "meta": {
            "created_utc": created_utc,
            "git_commit": commit,
            "engine_convention": V3.version,
            "rules_version": load_prop_rules().rules_version,
            "inputs_sha256": hashlib.sha256(MANIFEST_PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "in_sample_only": True,
            "bootstrap": {"primary_block": BLOCK_PRIMARY, "sensitivity_blocks": list(BLOCK_SENSITIVITY), "resamples": 2000, "seed": 2},
            "null_seeds": 20,
            "max_accounts": MAX_ACCOUNTS,
        },
        "caveat": CAVEAT,
        "headline": head,
        "pooled": pooled,
        "instruments": instruments,
    }


def main() -> None:
    require_frozen()
    configs = all_configs()
    instruments: Dict[str, dict] = {}
    for symbol in INSTRUMENTS:
        bars, _ = load_merged(symbol)
        days = [dt.date.fromordinal(int(d)) for d in np.unique(bars["wall_day"])]
        del bars
        start_dates = days[1: len(days) - 59]
        n = len(start_dates)
        weights = {block: block_weights(n, block) for block in (BLOCK_PRIMARY, *BLOCK_SENSITIVITY)}
        rows = []
        for i, config in enumerate(configs):
            rows.append(summarize_config(load_arrays(config_path(symbol, config)), start_dates, weights))
            if (i + 1) % 100 == 0:
                print(symbol, i + 1, flush=True)
        instruments[symbol] = summarize_instrument(symbol, configs, rows)
        instruments[symbol]["start_dates"] = [d.isoformat() for d in start_dates]
        del weights
    pooled = pooled_summary(instruments)
    head = headline(instruments)
    for data in instruments.values():
        data.pop("_distinct")
        for row in data["configs"]:
            row.pop("_null_rates")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    results = results_document(instruments, pooled, head, commit, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"))
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(results, allow_nan=False), encoding="utf-8")
    tmp.replace(RESULTS_PATH)
    print("written", RESULTS_PATH, flush=True)


if __name__ == "__main__":
    main()
