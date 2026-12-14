"""One job's shards -> results.json. The per-config statistics are E2's (`pass_lab/aggregate.summarize_config`);
added here: the best-of-N caveat over the whole per-strategy register, and the skipped-trade counts."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import numpy as np

from propbt.engine.convention import V3
from propbt.eval_lab import register, store
from propbt.eval_lab.grid import Config, GridSpec
from propbt.research.pass_lab.aggregate import (
    distinct_representatives,
    summarize_config,
)
from propbt.research.pass_lab.cache import load_arrays
from propbt.research.pass_lab.stats import (
    BLOCK_PRIMARY,
    BLOCK_SENSITIVITY,
    block_weights,
    evidence,
    selection_benchmark,
)

PRIMARY = f"L{BLOCK_PRIMARY}"
TOP_N = 10


def weights_for(n_starts: int) -> dict[int, np.ndarray]:
    """A block cannot be longer than the list of starts (only a short test horizon gets near that)."""
    return {block: block_weights(n_starts, min(block, n_starts)) for block in (BLOCK_PRIMARY, *BLOCK_SENSITIVITY)}


def _neighbours(rows: dict, config: Config, spec: GridSpec) -> list[dict]:
    """The adjacent size and target values, all else equal."""
    out = []
    size_field = "contracts" if config.contracts is not None else "risk_usd"
    for field, values in ((size_field, getattr(spec, size_field)), ("target_r", spec.target_r)):
        value = getattr(config, field)
        if value is None:
            continue
        ordered = sorted(values)
        i = ordered.index(value)
        for j in (i - 1, i + 1):
            if 0 <= j < len(ordered):
                key = {**_key(config), field: ordered[j]}
                out.append({field: ordered[j], "gap": rows[tuple(key.values())]["gap"]})
    return out


def _key(config: Config) -> dict:
    return {name: getattr(config, name) for name in (
        "risk_usd", "contracts", "target_r", "max_trades", "profit_stop", "dll_on", "consistency", "session_arm")}


def _row(config: Config, arrays: dict, start_dates, weights, days) -> dict:
    row = summarize_config(arrays, start_dates, weights, days)
    total, skipped = int(arrays["signals_total"]), int(arrays["signals_skipped"])
    row.update(
        id=config.id, **_key(config),
        signals_total=total, signals_skipped=skipped,
        skipped_share=None if total == 0 else skipped / total,
        skipped_per_attempt=float(arrays["n_skipped"][0] / arrays["status"].shape[1]),
    )
    return row


def aggregate(
    spec: GridSpec, strategy, the_configs: list[Config], shard, start_dates, days, job_id: str,
    meta: dict,
) -> dict:
    """`shard(config)` is the path of that config's arrays."""
    n = len(start_dates)
    weights = weights_for(n)
    rows = [_row(c, load_arrays(shard(c)), start_dates, weights, days) for c in the_configs]
    for row in rows:
        row.pop("_touches")
    digests = [row.pop("_joint") for row in rows]
    reps, sizes, distinct = distinct_representatives(digests)
    benchmark = selection_benchmark(np.array([rows[i]["_null_rates"] for i in distinct]))
    seen = register.summary(strategy)
    overall = np.array(seen["benchmark"])
    for config, row, rep, size in zip(the_configs, rows, reps, sizes, strict=True):
        row.pop("_null_rates")
        row["duplicate_of"] = None if the_configs[rep].id == config.id else the_configs[rep].id
        row["duplicates"] = size
        row["evidence"] = evidence(row["gap"], row["gap_ci"][PRIMARY][0], overall)
    keyed = {tuple(_key(c).values()): row for c, row in zip(the_configs, rows, strict=True)}
    ranked = sorted(distinct, key=lambda i: (-rows[i]["gap"], -rows[i]["gap_ci"][PRIMARY][0], i))
    top = [{"id": rows[i]["id"], "neighbours": _neighbours(keyed, the_configs[i], spec)} for i in ranked[:TOP_N]]
    evidence_ids = [rows[i]["id"] for i in distinct if rows[i]["evidence"]]
    best = rows[ranked[0]]
    low, high = best["gap_ci"][PRIMARY]
    caveat = (
        f"Best of {seen['configs_evaluated']} configs ({seen['distinct_outcomes']} distinct outcomes) evaluated for "
        f"{strategy.id} across {seen['jobs']} job(s); this job: {len(the_configs)} configs, {len(distinct)} distinct. "
        f"In-sample: optimistic until out-of-sample confirms. The best of {len(overall)} random-entry seeds over the "
        f"same configs reached a gap of {overall.max() * 100:+.1f} points."
    )
    headline = (
        f"Best config {best['id']}: passes {best['pass_rate']:.1%} of attempts, random entries "
        f"{best['null_pass_rate']:.1%}, gap {best['gap'] * 100:+.1f} points (95% CI {low * 100:+.1f} to "
        f"{high * 100:+.1f}). " + (
            f"{len(evidence_ids)} config(s) meet the evidence rule (CI above zero and gap above every seed's best)."
            if evidence_ids else "No config meets the evidence rule (CI above zero and gap above every seed's best, "
            f"here {overall.max() * 100:+.1f} points): an edge was not detected, which does not show there is none."
        )
    )
    return {
        "meta": {
            **meta, "job": job_id, "created_utc": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "engine_convention": V3.version, "data_version": spec.data_version, "in_sample_only": True,
            "n_starts": n, "first_start": start_dates[0].isoformat(), "last_start": start_dates[-1].isoformat(),
            "horizon_days": spec.horizon_days, "seeds": spec.seeds,
            "bootstrap": {"primary_block": min(BLOCK_PRIMARY, n), "sensitivity_blocks": list(BLOCK_SENSITIVITY)},
        },
        "spec": spec.to_dict(),
        "caveat": caveat,
        "headline": headline,
        "n_nominal": len(the_configs),
        "n_distinct": len(distinct),
        "benchmark": [float(v) for v in benchmark],
        "register": seen,
        "largest_gap": best["gap"],
        "largest_gap_id": best["id"],
        "evidence_ids": evidence_ids,
        "top": top,
        "configs": rows,
        "start_dates": [d.isoformat() for d in start_dates],
    }


def write(path: Path, document: dict) -> None:
    store.write_json(path, document)
