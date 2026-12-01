"""tests/synthetic/classification.json accounts for EVERY `needs_data` test.

Each is one of: "a" (passes unchanged on the synthetic market: the plugin runs it in CI), "b" (needs a small
date/value/seed change: a synthetic port names it in `port`), "c" (inherently real-data, with the reason). A new
`needs_data` test without an entry, an entry whose test is gone, a "b" without a port that exists, or a "c"
without a reason fails here, so the real-only set cannot grow unnoticed. Every class "a" entry also carries the vacuity
audit's verdict (tests/synthetic/audit.py): "clear" (not flagged), "confirmed" (flagged; what it exercised) or "ported"
(flagged; the synthetic test that adds the missing premise).
"""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from propbt.config import PROJECT_ROOT
from tests.synthetic.plugin import CLASSIFICATION


def _collect(marker: str, *paths: str) -> set[str]:
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-m", marker, *paths],
        cwd=PROJECT_ROOT, capture_output=True, text=True, check=False,
    )
    assert r.returncode in (0, 5), r.stdout + r.stderr
    return {line.strip() for line in r.stdout.splitlines() if "::" in line}


@pytest.fixture(scope="module")
def classification() -> dict:
    return json.loads(CLASSIFICATION.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def collected() -> set[str]:
    return _collect("needs_data", "tests") | _collect("needs_data", "app/backend/tests")


def test_every_needs_data_test_is_classified_and_nothing_stale_is_listed(classification, collected):
    assert collected, "collection found no needs_data tests"
    assert set(classification) == collected


def test_each_entry_is_complete(classification):
    for node, entry in classification.items():
        assert entry["class"] in ("a", "b", "c"), node
        assert entry.get("reason"), f"{node}: say why"
        if entry["class"] == "b":
            assert entry.get("port"), f"{node}: a class b test names the synthetic test that ports it"
        if entry["class"] == "a":
            vac = entry.get("vacuity") or {}
            assert vac.get("result") in ("clear", "confirmed", "ported"), f"{node}: no vacuity verdict (tests/synthetic/audit.py)"
            if vac["result"] == "confirmed":
                assert vac.get("evidence"), f"{node}: say what it exercised"
            if vac["result"] == "ported":
                assert vac.get("port") and vac.get("why"), f"{node}: a vacuity port names the test and why"


def test_every_named_port_exists(classification):
    ports = {p for e in classification.values() for p in (e.get("port") or []) + (e.get("vacuity", {}).get("port") or [])}
    existing = _collect("synthetic", "tests/synthetic") | _collect("synthetic", "app/backend/tests/synthetic")
    missing = sorted(ports - existing)
    assert not missing, missing
