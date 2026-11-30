"""Repo-wide pytest gate policy: a skipped test is a FAILURE unless it is an explicit opt-in.

Why: four Autopilot restriction tests once went silently green-by-skip ("no suitable trade in the
window") after an engine default changed, and the gate still read "passed". A skip hides exactly the
regression the test exists for, so the gate no longer tolerates one by default.

Rules
- A skip whose reason starts with "opt-in:" is allowed (e.g. the PROPBT_SLOW=1 historical-bundle test).
  Spell it `reason="opt-in: slow, set PROPBT_SLOW=1"`.
- Any other skip (missing data file, data-dependent early exit, importorskip) is reported as FAILED
  with the skip reason, so it is fixed or made an explicit opt-in.
- Machine without the market-data parquets / news CSV: set PROPBT_ALLOW_SKIPS=1 to run the rest and
  leave skips as skips. Never set it for the verifier / phase gate.
- A `needs_data` test on a machine whose data dir (PROPBT_DATA_DIR, default data/) holds none of the data
  is skipped with a "needs data: ..." reason that names the dir, instead of failing deep inside with
  something like "unknown instrument 'MNQ'". By the rule above that skip is a FAILURE unless
  PROPBT_ALLOW_SKIPS=1. CI never gets there: it deselects them with `-m "not needs_data"`.
Applies to `python -m pytest` and `python -m pytest app/backend/tests` alike (rootdir conftest).
"""
from __future__ import annotations

import os

import pytest

OPT_IN_PREFIX = "opt-in:"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if os.environ.get("PROPBT_ALLOW_SKIPS") == "1" or not rep.skipped or hasattr(rep, "wasxfail"):
        return
    reason = str(rep.longrepr[2] if isinstance(rep.longrepr, tuple) else rep.longrepr)
    reason = reason.removeprefix("Skipped: ")
    if reason.startswith(OPT_IN_PREFIX):
        return
    rep.outcome = "failed"
    rep.longrepr = (
        f"SKIP NOT ALLOWED by the gate (conftest.py): {reason!r}. Fix the cause, or if this is a "
        f"deliberate opt-in start the reason with {OPT_IN_PREFIX!r}. "
        "(PROPBT_ALLOW_SKIPS=1 relaxes this on a machine without the data.)"
    )


def _no_data_reason():
    """Why market data is absent (None when any of it is there). Deliberately coarse -- nothing at all in
    the data dir -- so a machine with MNQ/MES but no ZN does not skip tests that could run."""
    from propbt.config import data_dir, load_data_paths

    root = data_dir()
    if any(p.exists() for p in load_data_paths().values()) or (root / "news_events.csv").exists():
        return None
    return (
        f"needs data: no market data in {root} (PROPBT_DATA_DIR, default data/); "
        "supply the files or deselect these tests with -m 'not needs_data'"
    )


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    if item.get_closest_marker("needs_data") is None:
        return
    reason = _no_data_reason()
    if reason:
        pytest.skip(reason)
