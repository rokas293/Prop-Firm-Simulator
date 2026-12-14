"""The per-strategy register: every config ever evaluated, across all jobs, whether or not the job finished. The
best-of-N caveat counts all of them, so a second sweep cannot hide the first.

One line per (params, symbol, data version, config, outcome). "Distinct" means distinct outcomes: two configs that
produced the same attempts are one experiment, as in E2.
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from propbt.eval_lab import store
from propbt.eval_lab.sim import STATUS_PASSED
from propbt.research.pass_lab.stats import selection_benchmark


def path(strategy) -> Path:
    return store.strategy_dir(strategy) / "register.jsonl"


def entry(arrays: dict[str, np.ndarray], **labels) -> dict:
    """`labels`: job, params_hash, symbol, data_version, config_id."""
    passes = arrays["status"] == STATUS_PASSED
    return {
        **labels, "digest": str(arrays["joint"]), "pass_rate": float(passes[0].mean()),
        "null_rates": [float(v) for v in passes[1:].mean(axis=1)],
    }


def _key(row: dict) -> tuple:
    return row["params_hash"], row["symbol"], row["data_version"], row["config_id"], row["digest"]


def read(strategy) -> list[dict]:
    file = path(strategy)
    if not file.exists():
        return []
    rows = {}
    for line in file.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            rows.setdefault(_key(row), row)
        except (ValueError, KeyError):
            continue          # the half-written last line of a killed run
    return list(rows.values())


def add(strategy, entries: Iterable[dict]) -> None:
    """Append what is not already there."""
    known = {_key(row) for row in read(strategy)}
    new = [e for e in entries if _key(e) not in known]
    if not new:
        return
    file = path(strategy)
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, "a", encoding="utf-8") as f:
        f.writelines(json.dumps(e) + "\n" for e in new)


def summary(strategy) -> dict:
    """How much has been looked at, and how good the best random-entry seed looked over all of it."""
    rows = read(strategy)
    distinct = {}
    for row in rows:
        distinct.setdefault((row["params_hash"], row["symbol"], row["data_version"], row["digest"]), row)
    benchmark = None
    if distinct:
        seeds = min(len(r["null_rates"]) for r in distinct.values())
        nulls = np.array([r["null_rates"][:seeds] for r in distinct.values()])
        benchmark = [float(v) for v in selection_benchmark(nulls)]
    return {
        "configs_evaluated": len({_key(r)[:4] for r in rows}),
        "distinct_outcomes": len(distinct),
        "jobs": len({r["job"] for r in rows}),
        "variants": sorted({f"{r['symbol']} dv{r['data_version']} params {r['params_hash']}" for r in rows}),
        "benchmark": benchmark,
    }
