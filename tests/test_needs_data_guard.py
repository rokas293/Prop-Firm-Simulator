"""A needs_data test on a machine with no market data says so (conftest.py), instead of failing deep inside."""
from __future__ import annotations

import os
import subprocess
import sys

from propbt.config import PROJECT_ROOT

MARKED = "tests/test_news.py::test_real_news_events_csv_loads_cleanly"   # a needs_data test


def _run(tmp_path, **env):
    full = {k: v for k, v in os.environ.items() if k != "PROPBT_ALLOW_SKIPS"}
    full.update({"PROPBT_DATA_DIR": str(tmp_path), "PYTHONDONTWRITEBYTECODE": "1", **env})
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-rsf", "-q", MARKED],
        cwd=PROJECT_ROOT, env=full, capture_output=True, text=True, check=False,
    )


def test_an_empty_data_dir_is_a_clear_needs_data_skip_when_skips_are_allowed(tmp_path):
    r = _run(tmp_path, PROPBT_ALLOW_SKIPS="1")
    assert r.returncode == 0, r.stdout
    assert "1 skipped" in r.stdout and "needs data: no market data in" in r.stdout and str(tmp_path) in r.stdout


def test_an_empty_data_dir_fails_the_gate_with_the_same_reason_by_default(tmp_path):
    r = _run(tmp_path)
    assert r.returncode == 1, r.stdout
    assert "SKIP NOT ALLOWED by the gate" in r.stdout and "needs data: no market data in" in r.stdout
