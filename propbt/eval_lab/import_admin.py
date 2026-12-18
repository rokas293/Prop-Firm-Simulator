"""Looking an import up by its file, and deleting one.

Kept out of trades.py on purpose: that file's bytes are part of every import's code hash.

A delete removes the imported trades and everything computed from them, but keeps the strategy's register.jsonl. The
register is the record of every config ever tried, so deleting and importing the same file again cannot reset the
best-of-N count.
"""
from __future__ import annotations

import shutil
from typing import Any

from propbt.eval_lab import job, store, trades

REGISTER = "register.jsonl"      # register.path()'s file name


def _jobs(strategy_id: str) -> list[dict[str, Any]]:
    return [j for j in job.list_jobs() if (j.get("spec") or {}).get("strategy") == strategy_id]


def result_count(strategy_id: str) -> int:
    """How many runs of this import have results on disk."""
    return sum(bool(j["has_results"]) for j in _jobs(strategy_id))


def find_by_source(source_sha256: str) -> dict[str, Any] | None:
    """The stored import of a file with these exact bytes, whatever its settings were: one with results first,
    then the newest."""
    found = [m for m in trades.list_imports() if m.get("source_sha256") == source_sha256]
    if not found:
        return None
    return max(found, key=lambda m: (result_count(m["strategy"]) > 0, m.get("created_utc", "")))


def delete(import_id: str) -> int:
    """Remove the import. Returns how many saved results went with it. KeyError: no such import. JobRunning: a run
    on it is still going, and nothing is removed."""
    manifest = trades.manifest_path(import_id)
    if not manifest.exists():
        raise KeyError(f"no such import {import_id!r}")
    strategy_id = trades.PREFIX + import_id
    jobs = _jobs(strategy_id)
    if any(j["status"] in job.ACTIVE for j in jobs):
        raise job.JobRunning(f"a run on {strategy_id} is still going")
    folder = store.import_root() / strategy_id
    if folder.exists():
        for child in folder.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            elif child.name != REGISTER:
                child.unlink()
    manifest.unlink()
    return sum(bool(j["has_results"]) for j in jobs)
