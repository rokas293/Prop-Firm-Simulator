"""The Eval Lab API's logic. It starts jobs and reads their files; every number comes from a job's results.json.

The Eval Lab needs the `research` extra (numba, psutil), which the backend image does not carry, so nothing from
`propbt.eval_lab` is imported until a request needs it.
"""
from __future__ import annotations

import hashlib
import json
import tempfile
import zipfile
import zoneinfo
from collections import Counter
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

import yaml

from app.backend.services import pass_lab_service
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


# ---- names and sentences: the UI shows these, never an internal id ------------------------------------------------

def _registry_document() -> dict:
    return yaml.safe_load(IDEAS_PATH.read_text(encoding="utf-8"))


def _names(manifests: list[dict]) -> dict[str, tuple[str, str | None]]:
    """Strategy id -> (the name the UI shows, its experiment code): the idea's, or for an import the file's name."""
    names = {sid: (idea["name"], idea.get("code")) for idea in _registry_document()["ideas"] for sid in idea["strategies"]}
    files = Counter(manifest["name"] for manifest in manifests)
    for manifest in manifests:
        label = f"Imported · {manifest['name']}"
        if files[manifest["name"]] > 1:      # the same file name imported twice: tell them apart by when
            label += f" · {manifest['created_utc'][:16].replace('T', ' ')}"
        names.setdefault(manifest["strategy"], (label, None))
    return names


def _verdict(document: dict) -> dict:
    """The evidence rule's answer for this job, as a title and one sentence."""
    found, tested = len(document["evidence_ids"]), document["n_distinct"]
    noun = "configs" if tested == document["n_nominal"] else "distinct configs"
    if found:
        verb = "beats" if found == 1 else "beat"
        return {"edge": True, "title": "Edge detected", "detail": (
            f"{found} of {tested} {noun} {verb} random entries at the same sizing by more than chance would, "
            f"in-sample only, so out-of-sample data still has to confirm it.")}
    return {"edge": False, "title": "No edge detected", "detail": (
        f"None of the {tested} {noun} tested beat random entries at the same sizing by more than chance would, "
        f"which does not prove there is no edge.")}


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def _caveat(document: dict, name: str) -> dict:
    """The best-of-N caveat twice: one line that is always on screen, and the full sentences behind it."""
    seen = document["register"]
    full = (
        f"Best of {_plural(seen['configs_evaluated'], 'config')} "
        f"({_plural(seen['distinct_outcomes'], 'distinct outcome')}) evaluated for {name} across "
        f"{_plural(seen['jobs'], 'run')}; this run: {_plural(document['n_nominal'], 'config')}, "
        f"{document['n_distinct']} distinct. In-sample: optimistic until out-of-sample confirms."
    )
    if seen.get("benchmark"):
        full += (f" The best of {len(seen['benchmark'])} random-entry seeds over the same configs reached a gap of "
                 f"{max(seen['benchmark']) * 100:+.1f} points.")
    short = (f"In-sample, best of {_plural(seen['configs_evaluated'], 'config')} tried: optimistic until "
             f"out-of-sample confirms.")
    return {"caveat": full, "caveat_short": short}


def strategies() -> list[dict]:
    _, _, registry, trades, _ = _lab()
    manifests = trades.list_imports()
    names = _names(manifests)
    ids = [*registry.NATIVE, *(manifest["strategy"] for manifest in manifests)]
    markets = {manifest["strategy"]: manifest for manifest in manifests}
    out = []
    for strategy_id in ids:
        strategy = registry.get_strategy(strategy_id)
        name, code = names.get(strategy.id, (strategy.id, None))
        out.append({
            "id": strategy.id, "name": name, "code": code, "kind": strategy.kind, "sizing": strategy.sizing,
            "dimensions": sorted(strategy.dimensions), "params": strategy.params(),
            # an imported trade list exists on one market only; a native strategy runs on any
            "symbol": markets.get(strategy.id, {}).get("symbol"),
            "data_version": markets.get(strategy.id, {}).get("data_version"),
        })
    return out


def _import_admin():
    _lab()
    from propbt.eval_lab import import_admin

    return import_admin


def _reconciled(report: dict) -> dict:
    """The report with what the page shows worked out here: how many trades were matched, and our totals next to
    TradingView's. A level-mode report holds both totals already; a bar-mode one matched every trade."""
    if "share_within" not in report:
        return report
    totals = report.get("totals") or {}
    if totals:
        rows = [("All trades", totals["all_trades"]), ("Matched only", totals["matched_only"])]
        matched = totals["matched_only"]["trades"]
    else:
        matched = report["trades"]
        rows = [("All trades", {
            "trades": report["trades"], "our_points": report["our_total_points"],
            "tradingview_points": report["their_total_points"], "difference_points": report["total_diff_points"],
        })]
    return {**report, "matched_trades": matched, "matched_share": matched / report["trades"],
            "totals_rows": [{"label": label, **row} for label, row in rows]}


def _import_view(manifest: dict, names: dict, reused: bool = False, differs: list[str] | None = None) -> dict:
    name, _ = names.get(manifest["strategy"], (manifest["name"], None))
    return {**manifest, "reconciliation": _reconciled(manifest["reconciliation"]), "label": name,
            "n_results": _import_admin().result_count(manifest["strategy"]), "reused": reused, "differs": differs or []}


def imports() -> list[dict]:
    manifests = _lab()[3].list_imports()
    names = _names(manifests)
    newest = sorted(manifests, key=lambda m: m.get("created_utc", ""), reverse=True)
    return [_import_view(m, names) for m in newest]


def delete_import(import_id: str) -> dict:
    job = _lab()[0]
    try:
        return {"id": import_id, "deleted_results": _import_admin().delete(import_id)}
    except KeyError as e:
        raise NotFound("no such import: it may already have been deleted") from e
    except job.JobRunning as e:
        raise Conflict("A run on this import is still going. Cancel it or wait for it to finish, then delete.") from e
    except OSError as e:
        raise Conflict(f"Some of its files are in use and could not be removed. Try again in a moment. ({e})") from e


def _differences(manifest: dict, timezone: str, symbol: str, data_version: int, bar_minutes: int,
                 fill_mode: str) -> list[str]:
    """Which of the asked-for settings the stored import was not made with."""
    asked = (("chart timezone", timezone, manifest["chart_timezone"]), ("symbol", symbol, manifest["symbol"]),
             ("data version", data_version, manifest["data_version"]),
             ("bar minutes", bar_minutes, manifest["bar_minutes"]))
    out = [label for label, wanted, stored in asked if wanted != stored]
    if fill_mode != "auto" and fill_mode != manifest.get("fill_mode", "bar"):
        out.append("fill mode")
    return out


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
    existing = _import_admin().find_by_source(hashlib.sha256(content).hexdigest())
    if existing:      # the same file again: the stored import is the answer, nothing new is written
        return _import_view(existing, _names(trades.list_imports()), reused=True,
                            differs=_differences(existing, timezone, symbol, data_version, bar_minutes, fill_mode))
    try:
        zoneinfo.ZoneInfo(timezone)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError) as e:
        raise Refused(f"unknown timezone {timezone!r}") from e
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"upload{suffix}"
        path.write_bytes(content)
        try:
            manifest = trades.import_trades(path, timezone, symbol, data_version, bar_minutes, tolerance,
                                            name=Path(filename).name, fill_mode=fill_mode)
        except trades.ImportRefused as e:
            raise Refused(str(e), None if e.report is None else _reconciled(e.report)) from e
        except (zipfile.BadZipFile, ElementTree.ParseError, IndexError) as e:
            raise Refused("the file could not be read as a TradingView export") from e
        except (ValueError, KeyError, OSError) as e:
            raise Refused(str(e)) from e
    return _import_view(manifest, _names(trades.list_imports()))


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
    strategy_id = document["spec"]["strategy"]
    name, code = _names(_lab()[3].list_imports()).get(strategy_id, (strategy_id, None))
    label = f"{name} ({code})" if code else name
    summary.update(strategy_name=name, verdict=_verdict(document), **_caveat(document, label))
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
    """The newest finished job per (symbol, data version) of one strategy, with its best config."""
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
        out.append({
            "job": line["job"], "strategy": strategy_id, "symbol": symbol, "data_version": data_version,
            "created_utc": line["created_utc"], "current": line["current"],
            "first_start": summary["meta"]["first_start"], "last_start": summary["meta"]["last_start"],
            "best": summary["top"][0], "evidence_count": len(summary["evidence_ids"]), "n_configs": summary["n_nominal"],
            "verdict": summary["verdict"], "caveat": summary["caveat"], "caveat_short": summary["caveat_short"],
        })
    return out


PASS_LAB_FIELDS = (
    "risk_usd", "target_r", "max_trades", "profit_stop", "dll_on", "consistency", "session_arm",
    "pass_rate", "null_pass_rate", "gap", "gap_ci", "evidence",
)


def _pass_lab_figures(data_version: int) -> list[dict]:
    """E2's headline numbers per instrument: the config with the highest raw pass rate, next to its random entries.
    Read from the Pass Lab results file, and never from the synthetic fixture that stands in for it."""
    try:
        document, source = pass_lab_service.load_results()
    except (pass_lab_service.ResultsUnavailable, pass_lab_service.ResultsUnreadable):
        return []
    if source != "results" or pass_lab_service.is_synthetic(document):
        return []
    out = []
    for symbol, instrument in sorted(document["instruments"].items()):
        configs = instrument["configs"]
        best = max(configs.values() if isinstance(configs, dict) else configs, key=lambda row: row["pass_rate"])
        tried = int(instrument["n_nominal"])
        short = f"In-sample, best of {_plural(tried, 'config')} tried: optimistic until out-of-sample confirms."
        out.append({
            "symbol": symbol, "data_version": data_version, "n_configs": tried,
            "first_start": instrument["start_dates"][0], "last_start": instrument["start_dates"][-1],
            "best": {field: best[field] for field in PASS_LAB_FIELDS},
            "headline": document["headline"], "caveat_short": short, "caveat": f"{document['headline']} {short}",
        })
    return out


def ideas() -> list[dict]:
    """Every idea in ideas.yaml, then each strategy no idea claims ("unlogged": the funnel says log it first)."""
    document = _registry_document()
    try:
        names = {s["id"]: s["name"] for s in strategies()}
        lines = results()
    except Unavailable:
        names, lines = {}, []
    claimed = {sid for idea in document["ideas"] for sid in idea["strategies"]}
    entries = [dict(idea, log=idea.get("log")) for idea in document["ideas"]]
    for entry in entries:
        source = entry.pop("pass_lab", None)
        entry["pass_lab"] = _pass_lab_figures(source["data_version"]) if source else []
        entry["from_pass_lab"] = bool(source)
    entries += [
        {"id": sid, "name": name, "rules": "Imported from a TradingView export. It is not in the funnel log yet: write "
                                         "its rules in EXPERIMENT_LOG.md first.",
         "stage": None, "status": "unlogged", "kill_reason": None, "strategies": [sid], "log": None}
        for sid, name in names.items() if sid not in claimed
    ]
    for entry in entries:
        entry["results"] = [r for sid in entry["strategies"] for r in _latest_results(lines, sid)]
    return entries
