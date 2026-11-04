"""Serves the E2 Pass Lab results file to the dashboard. It only reads: every number comes from the file written by
`propbt/research/pass_lab/aggregate.py`, or from the synthetic fixture while no real results exist.

The real file always wins. A document counts as synthetic if it says so, and the fixture path is only ever accepted
if it says so, so a fixture can never be shown as a result.

Sample-attempt replay is wired through the API but off (`SAMPLE_RERUN_ENABLED`): nothing here can start the engine
until real results exist and the flag and the job are added together.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.backend.config import get_pass_lab_fixture_path, get_pass_lab_results_path
from propbt.config import load_prop_rules
from propbt.engine.convention import V3
from propbt.research.pass_lab.freeze import MANIFEST_PATH

SAMPLE_RERUN_ENABLED = False
SAMPLE_OFF_SYNTHETIC = "Replay is off: this is a synthetic fixture, so there is no real attempt to re-run."
SAMPLE_OFF_NOT_BUILT = "Replay is off until the engine re-run is enabled for real results."
SAMPLE_OUTCOMES = ("passed", "failed")


class ResultsUnavailable(Exception):
    """No results file and no fixture."""


class ResultsUnreadable(Exception):
    """A file exists but cannot be served."""


class UnknownInstrument(Exception):
    pass


class UnknownConfig(Exception):
    pass


class SampleUnavailable(Exception):
    """This config has no attempt with that outcome."""


class SampleRerunDisabled(Exception):
    pass


_lock = threading.Lock()
_cached: Optional[Tuple[Tuple[str, int, int], dict]] = None


def _read(path: Path) -> dict:
    """The parsed document, reloaded only when the file changes: it is several MB and read on every request."""
    global _cached
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _lock:
        if _cached is not None and _cached[0] == key:
            return _cached[1]
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise ResultsUnreadable(f"{path.name} is not valid JSON: {e}") from e
        if not isinstance(doc, dict) or "instruments" not in doc:
            raise ResultsUnreadable(f"{path.name} is not a Pass Lab results file")
        _cached = (key, doc)
        return doc


def load_results() -> Tuple[dict, str]:
    """(document, source): source is "results" or "fixture"."""
    real = get_pass_lab_results_path()
    if real.exists():
        return _read(real), "results"
    fixture = get_pass_lab_fixture_path()
    if fixture.exists():
        doc = _read(fixture)
        if doc.get("synthetic") is not True:
            raise ResultsUnreadable(f"{fixture.name} is at the fixture path but is not marked synthetic: refusing to serve it")
        return doc, "fixture"
    raise ResultsUnavailable("No Pass Lab results yet.")


def is_synthetic(doc: dict) -> bool:
    return doc.get("synthetic") is True


def _stale_reasons(meta: dict) -> List[str]:
    """Why real results no longer describe the code they would be read against."""
    reasons = []
    if meta.get("engine_convention") != V3.version:
        reasons.append(f"engine convention {meta.get('engine_convention')} vs {V3.version} now")
    rules = load_prop_rules().rules_version
    if meta.get("rules_version") != rules:
        reasons.append(f"rules version {meta.get('rules_version')} vs {rules} now")
    inputs = hashlib.sha256(MANIFEST_PATH.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    if meta.get("inputs_sha256") != inputs:
        reasons.append("the frozen inputs have changed")
    return reasons


def _sample_rerun(synthetic: bool) -> dict:
    if SAMPLE_RERUN_ENABLED and not synthetic:
        return {"enabled": True, "reason": None}
    return {"enabled": False, "reason": SAMPLE_OFF_SYNTHETIC if synthetic else SAMPLE_OFF_NOT_BUILT}


def status() -> dict:
    try:
        doc, source = load_results()
    except ResultsUnavailable:
        return {"available": False, "synthetic": False, "source": None, "stale_reasons": [], "instruments": [],
                "sample_rerun": {"enabled": False, "reason": SAMPLE_OFF_NOT_BUILT}}
    synthetic = is_synthetic(doc)
    return {
        "available": True,
        "synthetic": synthetic,
        "source": source,
        "caveat": doc["caveat"],
        "headline": doc["headline"],
        "meta": doc["meta"],
        # A fixture was never run against this code, so "stale" means nothing for it.
        "stale_reasons": [] if synthetic else _stale_reasons(doc["meta"]),
        "pooled": doc["pooled"],
        "sample_rerun": _sample_rerun(synthetic),
        "instruments": [
            {
                "symbol": symbol, "n_nominal": data["n_nominal"], "n_distinct": data["n_distinct"],
                "largest_gap": data["largest_gap"], "largest_gap_id": data["largest_gap_id"],
                "evidence_ids": data["evidence_ids"], "benchmark": data["benchmark"], "touches": data["touches"],
                "first_signal_session_share": data["first_signal_session_share"],
                "floor_overshoot_max": data["floor_overshoot_max"], "n_starts": len(data["start_dates"]),
                # Amendment 2, report-only: placebo label, max-T and the gross-R table.
                "placebo": data["placebo"], "max_t": data["max_t"], "gross_r": data["gross_r"],
            }
            for symbol, data in doc["instruments"].items()
        ],
    }


def _instrument(symbol: str) -> Tuple[dict, dict]:
    doc, _ = load_results()
    try:
        return doc, doc["instruments"][symbol]
    except KeyError:
        raise UnknownInstrument(f"Unknown instrument {symbol!r}") from None


GRID_FIELDS = ("id", "risk_usd", "target_r", "max_trades", "profit_stop", "dll_on", "consistency", "session_arm",
               "pass_rate", "null_pass_rate", "gap", "gap_ci", "accounts_per_pass", "duplicate_of", "duplicates", "evidence",
               "t", "placebo_gap_range", "anti_a_gap")


def grid(symbol: str) -> List[dict]:
    """Every config on one instrument, without the heavy per-config curves."""
    _, data = _instrument(symbol)
    return [{name: row[name] for name in GRID_FIELDS} for row in data["configs"]]


def top10(symbol: str) -> dict:
    doc, data = _instrument(symbol)
    by_id = _by_id(data)
    rows = []
    for entry in data["top10"]:
        row = by_id[entry["id"]]
        rows.append({**{name: row[name] for name in GRID_FIELDS}, "neighbours": entry["neighbours"], "stress": entry["stress"]})
    return {"caveat": doc["caveat"], "rows": rows}


def _by_id(data: dict) -> Dict[str, dict]:
    return {row["id"]: row for row in data["configs"]}


def _config(symbol: str, config_id: str) -> dict:
    _, data = _instrument(symbol)
    row = _by_id(data).get(config_id)
    if row is None:
        raise UnknownConfig(f"Unknown config {config_id!r} on {symbol}")
    return row


def _cost_per_pass(periods_per_pass: Optional[float], period_price: Optional[float]) -> Optional[float]:
    if period_price is None or periods_per_pass is None:
        return None
    return period_price * periods_per_pass


def config_detail(symbol: str, config_id: str, period_price: Optional[float] = None) -> dict:
    """One config in full. No price is hard-coded: `period_price` is what the user typed, per billing period
    (docs/experiments/E2_prereg.md Amendment 2 item 3)."""
    row = _config(symbol, config_id)
    return {
        **row,
        "period_price": period_price,
        "cost_per_pass": _cost_per_pass(row["billing_periods_per_pass"], period_price),
        "null_cost_per_pass": _cost_per_pass(row["null_billing_periods_per_pass"], period_price),
    }


def request_sample(symbol: str, config_id: str, outcome: str) -> dict:
    """Open a config's median-duration attempt in replay. Validates the request, then refuses while replay is off."""
    row = _config(symbol, config_id)
    start = row["sample_start"].get(outcome)
    if start is None:
        raise SampleUnavailable(f"{config_id} on {symbol} has no {outcome} attempt")
    doc, _ = load_results()
    rerun = _sample_rerun(is_synthetic(doc))
    if not rerun["enabled"]:
        raise SampleRerunDisabled(rerun["reason"])
    raise SampleRerunDisabled(SAMPLE_OFF_NOT_BUILT)
