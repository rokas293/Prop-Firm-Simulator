"""The Eval Lab API's logic. It starts jobs and reads their files; every number comes from a job's results.json.

The Eval Lab needs the `research` extra (numba, psutil), which the backend image does not carry, so nothing from
`propbt.eval_lab` is imported until a request needs it.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ROW_FIELDS = (
    "id", "risk_usd", "contracts", "target_r", "max_trades", "profit_stop", "dll_on", "consistency", "session_arm",
    "pass_rate", "null_pass_rate", "gap", "gap_ci", "accounts_per_pass", "duplicate_of", "duplicates", "evidence",
    "signals_total", "signals_skipped", "skipped_share",
)


class Unavailable(RuntimeError):
    """The research extra is not installed."""


class NotFound(KeyError):
    pass


class Conflict(RuntimeError):
    pass


class Refused(ValueError):
    def __init__(self, message: str, report: dict | None = None):
        super().__init__(message)
        self.report = report


def _lab():
    try:
        from propbt.eval_lab import job, parity, strategies, trades
        from propbt.eval_lab.grid import GridSpec
    except ImportError as e:
        raise Unavailable(f"the Eval Lab needs the research extra (numba, psutil): {e}") from e
    return job, parity, strategies, trades, GridSpec


def strategies() -> list[dict]:
    _, _, registry, trades, _ = _lab()
    ids = [*registry.NATIVE, *(manifest["strategy"] for manifest in trades.list_imports())]
    out = []
    for strategy_id in ids:
        strategy = registry.get_strategy(strategy_id)
        out.append({
            "id": strategy.id, "kind": strategy.kind, "sizing": strategy.sizing,
            "dimensions": sorted(strategy.dimensions), "params": strategy.params(),
        })
    return out


def imports() -> list[dict]:
    return _lab()[3].list_imports()


def import_list(content: bytes, filename: str, timezone: str, symbol: str, data_version: int, bar_minutes: int,
                tolerance: dict, fill_mode: str = "auto") -> dict:
    _, _, _, trades, _ = _lab()
    if not content:
        raise Refused("the request body is empty: send the XLSX or CSV export as the body")
    if len(content) > MAX_UPLOAD_BYTES:
        raise Refused("the file is over 10 MB")
    suffix = Path(filename).suffix.lower()
    if suffix not in (".xlsx", ".csv"):
        raise Refused("the file name must end in .xlsx or .csv")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"upload{suffix}"
        path.write_bytes(content)
        try:
            return trades.import_trades(path, timezone, symbol, data_version, bar_minutes, tolerance,
                                        name=Path(filename).name, fill_mode=fill_mode)
        except trades.ImportRefused as e:
            raise Refused(str(e), e.report) from e
        except (ValueError, KeyError, OSError) as e:
            raise Refused(str(e)) from e


def start_job(spec: dict) -> dict:
    job, parity, _, _, grid_spec = _lab()
    try:
        return job.start(grid_spec.from_dict(spec))
    except (parity.NoCertificate, job.JobRunning) as e:
        raise Conflict(str(e)) from e
    except (ValueError, KeyError, TypeError, OSError) as e:
        raise Refused(str(e)) from e


def jobs() -> list[dict]:
    return _lab()[0].list_jobs()


def get_job(job_id: str) -> dict:
    job = _lab()[0]
    try:
        return job.get(job_id)
    except job.UnknownJob:
        raise NotFound(f"no job {job_id!r}") from None


def cancel_job(job_id: str) -> dict:
    job = _lab()[0]
    try:
        return job.cancel(job_id)
    except job.UnknownJob:
        raise NotFound(f"no job {job_id!r}") from None


def _document(job_id: str) -> dict:
    job = _lab()[0]
    try:
        path = job.find(job_id) / "results.json"
    except job.UnknownJob:
        raise NotFound(f"no job {job_id!r}") from None
    if not path.exists():
        raise NotFound(f"job {job_id} has no results yet")
    return json.loads(path.read_text(encoding="utf-8"))


def results() -> list[dict]:
    """One line per job that has results."""
    out = []
    for state in jobs():
        if state.get("has_results"):
            document = _document(state["id"])
            out.append({"job": state["id"], "headline": document["headline"], "caveat": document["caveat"],
                        "spec": document["spec"], "created_utc": document["meta"]["created_utc"]})
    return out


def result_summary(job_id: str) -> dict:
    document = _document(job_id)
    rows = {row["id"]: row for row in document["configs"]}
    summary = {k: v for k, v in document.items() if k not in ("configs", "start_dates", "top")}
    summary["top"] = [{**_grid_row(rows[t["id"]]), "neighbours": t["neighbours"]} for t in document["top"]]
    return summary


def _grid_row(row: dict) -> dict:
    return {name: row[name] for name in ROW_FIELDS}


def grid(job_id: str) -> list[dict]:
    return [_grid_row(row) for row in _document(job_id)["configs"]]


def config_detail(job_id: str, config_id: str) -> dict:
    for row in _document(job_id)["configs"]:
        if row["id"] == config_id:
            return row
    raise NotFound(f"no config {config_id!r} in job {job_id}")
