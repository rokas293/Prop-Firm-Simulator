"""The Eval Lab API's logic. It starts jobs and reads their files; every number comes from a job's results.json.

The Eval Lab needs the `research` extra (numba, psutil), which the backend image does not carry, so nothing from
`propbt.eval_lab` is imported until a request needs it.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Literal

import yaml

from propbt.config import PROJECT_ROOT

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
IDEAS_PATH = PROJECT_ROOT / "propbt" / "config" / "ideas.yaml"
# The key of the primary block bootstrap in every `gap_ci`. It is the block length asked for, not the one used: a short
# horizon clips the block (meta.bootstrap.primary_block) but the key stays L60 (propbt.eval_lab.results.PRIMARY).
CI_KEY = "L60"
PARITY_COMMAND = "python -m propbt.eval_lab parity spec.json"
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
                        "spec": document["spec"], "created_utc": document["meta"]["created_utc"],
                        "current": _is_current(state["id"], document["spec"])})
    return out


def _is_current(job_id: str, spec: dict) -> bool:
    """Would this spec be the same job today? False when the simulator, the strategy or the rules changed since."""
    job, _, _, _, grid_spec = _lab()
    try:
        return job.resolve_spec(grid_spec.from_dict(spec))[4] == job_id
    except (ValueError, KeyError, TypeError, OSError):
        return False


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


# ---- preview: what Run would do, without doing it ----------------------------------------------------------------

_PARITY_WORDS = (
    ("no parity certificate", "This strategy has not had its parity check on this data and code yet."),
    ("parity did not pass", "The last parity check found differences between the engine and the fast simulator."),
    ("bar file has changed", "The bar file changed after the parity check ran, so it has to run again."),
)


def _parity_reason(message: str) -> str:
    for needle, words in _PARITY_WORDS:
        if needle in message:
            return words
    return message


def preview(spec: dict) -> dict:
    """The job this spec would be: how many configs, whether its results already exist, whether it may start."""
    job, parity, _, _, grid_spec = _lab()
    from propbt.eval_lab.grid import configs
    try:
        resolved, _, _, directory, job_id = job.resolve_spec(grid_spec.from_dict(spec))
    except (ValueError, KeyError, TypeError) as e:
        raise Refused(str(e)) from e
    reason = None
    try:
        parity.require_certificate(resolved)
    except parity.NoCertificate as e:
        reason = _parity_reason(str(e))
    state = job._described(directory)
    return {
        "job_id": job_id, "n_configs": len(configs(resolved)), "cached": bool(state and state["has_results"]),
        "status": None if state is None else state["status"], "needs_parity": reason is not None, "reason": reason,
        "parity_command": None if reason is None else PARITY_COMMAND, "spec": resolved.to_dict(),
    }


# ---- one sample attempt, played by the engine --------------------------------------------------------------------

def sample(job_id: str, config_id: str, outcome: Literal["passed", "failed"]) -> dict:
    from propbt.eval_lab import sample as sampler
    job = _lab()[0]
    document = _document(job_id)
    row = next((r for r in document["configs"] if r["id"] == config_id), None)
    if row is None:
        raise NotFound(f"no config {config_id!r} in job {job_id}")
    try:
        return sampler.sample_attempt(job.find(job_id), document["spec"], config_id, outcome,
                                      row["sample_start"][outcome])
    except sampler.NoSample as e:
        raise NotFound(str(e.args[0])) from e


# ---- the idea registry joined to the latest results ---------------------------------------------------------------

def _latest_results(lines: list[dict], strategy_id: str) -> list[dict]:
    """The newest finished job per (symbol, data version) of one strategy, with its best config's numbers."""
    newest: dict[tuple, dict] = {}
    for line in lines:
        spec = line["spec"]
        if spec["strategy"] != strategy_id:
            continue
        key = (spec["symbol"], spec["data_version"])
        if key not in newest or line["created_utc"] > newest[key]["created_utc"]:
            newest[key] = line
    out = []
    for (symbol, data_version), line in sorted(newest.items()):
        summary = result_summary(line["job"])
        best = summary["top"][0]
        primary = CI_KEY
        out.append({
            "job": line["job"], "symbol": symbol, "data_version": data_version, "created_utc": line["created_utc"],
            "best_config_id": best["id"], "pass_rate": best["pass_rate"], "null_pass_rate": best["null_pass_rate"],
            "gap": best["gap"], "gap_ci": best["gap_ci"][primary], "evidence_count": len(summary["evidence_ids"]),
            "n_configs": summary["n_nominal"], "headline": summary["headline"], "caveat": summary["caveat"],
        })
    return out


def ideas() -> list[dict]:
    """Every idea in ideas.yaml, then each strategy no idea claims ("unlogged": the funnel says log it first)."""
    document = yaml.safe_load(IDEAS_PATH.read_text(encoding="utf-8"))
    try:
        known = [s["id"] for s in strategies()]
        lines = results()
    except Unavailable:
        known, lines = [], []
    claimed = {sid for idea in document["ideas"] for sid in idea["strategies"]}
    entries = [dict(idea, log=idea.get("log")) for idea in document["ideas"]]
    entries += [
        {"id": sid, "name": sid, "rules": "Imported from a TradingView export. It is not in the funnel log yet: write "
                                         "its rules in EXPERIMENT_LOG.md first.",
         "stage": None, "status": "unlogged", "kill_reason": None, "strategies": [sid], "log": None}
        for sid in known if sid not in claimed
    ]
    for entry in entries:
        entry["results"] = [r for sid in entry["strategies"] for r in _latest_results(lines, sid)]
    return entries
