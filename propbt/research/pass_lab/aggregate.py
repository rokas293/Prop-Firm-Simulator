"""Turn the grid's per-config files into the one results file the backend serves (reports/E2/results/pass_lab.json).
Everything a reader sees is computed here, by the rules in docs/experiments/E2_prereg.md sections 7 and 9 and Amendment 2.
It refuses to run until the grid's files match the committed digest.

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
from propbt.research.pass_lab.freeze import MANIFEST_PATH, require_grid_digest, require_runner_ready, tag_commit
from propbt.research.pass_lab.grid import INSTRUMENTS, RISK_USD, TARGET_R, PassLabConfig, all_configs
from propbt.research.pass_lab.report_only import (
    GROSS_PRIMARY_BLOCK, HEADLINE_NOT_ABOVE, STRESS_COMMISSION_ADD, STRESS_SLIPPAGE_TICKS, placebo_fields, placebo_summary,
)
from propbt.research.pass_lab.run_grid import GRID_DIR, config_path, gross_r_path, placebo_path, stress_path
from propbt.research.pass_lab.stats import (
    BLOCK_PRIMARY, BLOCK_SENSITIVITY, MAX_ACCOUNTS, accounts_per_pass, billing_periods, block_weights, chained_accounts, ci,
    evidence, fail_split, gap_samples, independent_curve, max_t_summary, neighbour_keys, pass_rate_samples, percentile_or_none,
    periods_per_pass, selection_benchmark, studentized_gaps,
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


def summarize_config(
    arrays: Dict[str, np.ndarray], start_dates: Sequence[dt.date], weights: Dict[int, np.ndarray], all_days: Sequence[dt.date],
) -> dict:
    """One config on one instrument. Row 0 of `arrays` is strategy A, the rest are the null seeds. `all_days` is the
    trading-day list that `end_pos` indexes: position p is trading day p + 1, as in `run_grid.run_config`."""
    status, end_pos, entries, events = arrays["status"], arrays["end_pos"], arrays["n_entries"], arrays["events"]
    n = status.shape[1]
    positions = np.arange(n)
    passes = status == STATUS_PASSED
    a, nulls = passes[0], passes[1:]
    days = end_pos - positions + 1
    ordinals = np.array([d.toordinal() for d in all_days], dtype=np.int64)
    periods = billing_periods(ordinals[positions + 1], ordinals[end_pos.astype(np.int64) + 1])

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
        "billing_periods_per_pass": periods_per_pass(periods[0], a),
        "null_billing_periods_per_pass": periods_per_pass(periods[1:], nulls),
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

    # Amendment 2 items 1 and 4, report-only. Both read rows already de-duplicated above, and neither feeds anything there.
    distinct_rates = np.array([rows[i]["pass_rate"] for i in distinct])
    t_all, _ = studentized_gaps(np.array([r["pass_rate"] for r in rows]), np.array([r["_null_rates"] for r in rows]))
    for row, t in zip(rows, t_all):
        row["t"] = None if np.isnan(t) else float(t)
    max_t = max_t_summary(distinct_rates, null_rates)

    keyed = {(c.risk_usd, c.target_r, c.max_trades, c.profit_stop, c.dll_on, c.consistency, c.session_arm): r
             for c, r in zip(configs, rows)}
    ranked = sorted(distinct, key=lambda i: (-rows[i]["gap"], -rows[i]["gap_ci"][f"L{BLOCK_PRIMARY}"][0], i))
    top10 = []
    for i in ranked[:10]:
        top10.append({"id": rows[i]["id"], "neighbours": _neighbours(keyed, configs[i])})

    placebo = None
    if "_rotation_gaps" in rows[0]:
        placebo = placebo_summary(
            rows[ranked[0]]["gap"], np.array([rows[i]["_rotation_gaps"] for i in distinct]), np.array([rows[i]["anti_a_gap"] for i in distinct]),
        )
        for row in rows:
            row.pop("_rotation_gaps")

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
        "placebo": placebo,
        "max_t": max_t,
        "touches": dict(touches),
        "first_signal_session_share": {
            name: float(np.mean([r["session_share"][name] for r in first_signal])) for name in SESSION_NAMES
        } if first_signal else None,
        "floor_overshoot_max": max((r["floor_overshoot_rate"] or 0.0) for r in rows),
        "configs": rows,
        "_distinct": distinct,
    }


def pooled_summary(instruments: Dict[str, dict]) -> dict:
    """Section 9's pooled benchmark and the top-3 rule, across both instruments. Amendment 2 item 5: a top 3 is named only
    if at least one config meets the evidence rule. If none does, there is no OOS run and the in-sample result is final."""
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
    oos_eligible = any(r["evidence"] for _, r in candidates)
    return {
        "benchmark": pooled.tolist(),
        "largest_gap": ranked[0][1]["gap"],
        "oos_eligible": oos_eligible,
        "top3": [
            {"symbol": s, "id": r["id"], "gap": r["gap"], "gap_ci": r["gap_ci"][f"L{BLOCK_PRIMARY}"], "evidence": r["evidence"]}
            for s, r in ranked[:3]
        ] if oos_eligible else [],
    }


def headline(instruments: Dict[str, dict]) -> str:
    qualifying = {s: d["evidence_ids"] for s, d in instruments.items() if d["evidence_ids"]}
    if not qualifying:
        return "No in-sample evidence that the strategy beats random entries at any tested sizing."
    def part(symbol: str, ids: List[str]) -> str:
        placebo = instruments[symbol].get("placebo")
        return f"{symbol}: {len(ids)} config(s)" + (HEADLINE_NOT_ABOVE if placebo and not placebo["above_rotations"] else "")

    parts = [part(s, ids) for s, ids in qualifying.items()]
    scope = "" if len(qualifying) == len(instruments) else " (one instrument only)"
    return "In-sample evidence under the pre-registered rule, " + ", ".join(parts) + scope + ". Unproven until OOS confirms."


def summarize_stress(status: np.ndarray, primary_weights: np.ndarray) -> dict:
    """One Top-10 config at the stressed terms. No ranking, benchmark or evidence verdict comes from this."""
    passes = status == STATUS_PASSED
    a, nulls = passes[0], passes[1:]
    rate_a, rate_null = float(a.mean()), float(nulls.mean(axis=1).mean())
    return {
        "pass_rate": rate_a, "null_pass_rate": rate_null, "gap": rate_a - rate_null,
        "gap_ci": list(ci(gap_samples(a, nulls, primary_weights))),
    }


def results_document(
    instruments: Dict[str, dict], pooled: dict, head: str, commit: str, created_utc: str, pre_grid_commit: Optional[str] = None,
) -> dict:
    """The file the backend serves. `fixture.py` writes the same shape, plus `"synthetic": true`; a test pins the two."""
    return {
        "meta": {
            "created_utc": created_utc,
            "git_commit": commit,
            "pre_grid_commit": pre_grid_commit,
            "engine_convention": V3.version,
            "data_version": 1,      # Pass Lab reads version 1 only (E2 stays a version 1 result, #47)
            "rules_version": load_prop_rules().rules_version,
            "inputs_sha256": hashlib.sha256(MANIFEST_PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
            "in_sample_only": True,
            "bootstrap": {"primary_block": BLOCK_PRIMARY, "sensitivity_blocks": list(BLOCK_SENSITIVITY), "resamples": 2000, "seed": 2},
            "null_seeds": 20,
            "max_accounts": MAX_ACCOUNTS,
            "stress": {"slippage_ticks": STRESS_SLIPPAGE_TICKS, "commission_add_usd": STRESS_COMMISSION_ADD},
            "gross_r_primary_block": GROSS_PRIMARY_BLOCK,
        },
        "caveat": CAVEAT,
        "headline": head,
        "pooled": pooled,
        "instruments": instruments,
    }


def _instrument_rows(symbol: str, configs: Sequence[PassLabConfig], with_placebo: bool) -> Tuple[List[dict], List[dt.date], Dict[int, np.ndarray]]:
    bars, _ = load_merged(symbol)
    days = [dt.date.fromordinal(int(d)) for d in np.unique(bars["wall_day"])]
    del bars
    start_dates = days[1: len(days) - 59]
    n = len(start_dates)
    weights = {block: block_weights(n, block) for block in (BLOCK_PRIMARY, *BLOCK_SENSITIVITY)}
    rows = []
    for i, config in enumerate(configs):
        row = summarize_config(load_arrays(config_path(symbol, config)), start_dates, weights, days)
        if with_placebo:
            row.update(placebo_fields(load_arrays(placebo_path(symbol, config))["status"], row["null_pass_rate"]))
        rows.append(row)
        if (i + 1) % 100 == 0:
            print(symbol, i + 1, flush=True)
    return rows, start_dates, weights


def top10_ids(symbol: str) -> List[str]:
    """The base-cost ranking, for the stress runs. It prints no result and writes nothing."""
    configs = all_configs()
    rows, _, _ = _instrument_rows(symbol, configs, with_placebo=False)
    return [entry["id"] for entry in summarize_instrument(symbol, configs, rows)["top10"]]


def main() -> None:
    require_runner_ready()
    require_grid_digest(GRID_DIR)
    configs = all_configs()
    by_id = {config.id: config for config in configs}
    instruments: Dict[str, dict] = {}
    for symbol in INSTRUMENTS:
        rows, start_dates, weights = _instrument_rows(symbol, configs, with_placebo=True)
        data = summarize_instrument(symbol, configs, rows)
        data["start_dates"] = [d.isoformat() for d in start_dates]
        for entry in data["top10"]:
            entry["stress"] = summarize_stress(load_arrays(stress_path(symbol, by_id[entry["id"]]))["status"], weights[BLOCK_PRIMARY])
        data["gross_r"] = json.loads(gross_r_path(symbol).read_text(encoding="utf-8"))
        instruments[symbol] = data
        del weights
    pooled = pooled_summary(instruments)
    head = headline(instruments)
    for data in instruments.values():
        data.pop("_distinct")
        for row in data["configs"]:
            row.pop("_null_rates")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    results = results_document(instruments, pooled, head, commit, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), tag_commit())
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(results, allow_nan=False), encoding="utf-8")
    tmp.replace(RESULTS_PATH)
    print("written", RESULTS_PATH, flush=True)


if __name__ == "__main__":
    main()
