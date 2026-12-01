"""Run the ORIGINAL `needs_data` tests, unchanged, against the synthetic market.

    python -m pytest -p tests.synthetic.plugin --synthetic-market -m needs_data
    python -m pytest app/backend/tests -p tests.synthetic.plugin --synthetic-market -m needs_data

`--synthetic-market` writes the synthetic market to a temp dir BEFORE any test module is imported and points
`PROPBT_DATA_DIR` at it for the whole process, so the tests' own loaders (`load_ohlcv`, the backend's
bar service, ...) read it exactly as they read the licensed files. Only the `needs_data` tests that
tests/synthetic/classification.json lists as class "a" (they pass as written on synthetic bars) are kept;
every other `needs_data` test is deselected, so a real-data-only test never fails on bars it was not written
for. `--synthetic-select=all` keeps every `needs_data` test (that is how the classification is made).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

CLASSIFICATION = Path(__file__).with_name("classification.json")


def load_classification() -> dict:
    return json.loads(CLASSIFICATION.read_text(encoding="utf-8")) if CLASSIFICATION.exists() else {}


def pytest_addoption(parser):
    group = parser.getgroup("synthetic market")
    group.addoption("--synthetic-market", action="store_true", default=False,
                    help="point PROPBT_DATA_DIR at the generated synthetic market for this run")
    group.addoption("--synthetic-select", choices=("manifest", "all"), default="manifest",
                    help="which needs_data tests to keep: those classified 'a' (default) or all of them")


def pytest_configure(config):
    if not config.getoption("--synthetic-market"):
        return
    from tests.synthetic.support import synthetic_data_dir

    os.environ["PROPBT_DATA_DIR"] = str(synthetic_data_dir())
    os.environ.pop("PROPBT_NEWS_EVENTS_PATH", None)


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--synthetic-market") or config.getoption("--synthetic-select") == "all":
        return
    keep_ids = {k for k, v in load_classification().items() if v.get("class") == "a"}
    kept, dropped = [], []
    for item in items:
        if item.get_closest_marker("needs_data") is None or item.nodeid in keep_ids:
            kept.append(item)
        else:
            dropped.append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept
