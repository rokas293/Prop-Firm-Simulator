"""Polish audit bug #2: a start date with no bars used to create a session that opened blank.

The synthetic market has bars in three blocks (2023-03, 2024-02, 2025-03), so the calendar between them is a real gap.
"""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.backend.main import app

pytestmark = pytest.mark.synthetic
client = TestClient(app)


@pytest.fixture(autouse=True)
def _sessions_dir(synthetic_env, tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_BT_SESSIONS_DIR", str(tmp_path / "bt_sessions"))


def _unix(et: str) -> int:
    return int(pd.Timestamp(et, tz="America/New_York").timestamp())


def _create(**body):
    return client.post("/api/bt-sessions", json={"instrument": "MNQ", "base_timeframe": "1min", **body})


def test_a_start_inside_a_data_gap_is_refused_in_words():
    r = _create(start_time=_unix("2024-03-05 09:30"))
    assert r.status_code == 400
    assert r.json()["detail"] == ("MNQ has no bars around 5 Mar 2024: the last one before it is on 23 Feb 2024 and "
                                  "the next one is on 2 Mar 2025. Choose a start date with data.")


def test_a_weekend_start_still_opens():
    assert _create(start_time=_unix("2024-02-10 09:30")).status_code == 200      # Saturday: Sunday's open follows


@pytest.mark.parametrize("duration", [None, 3600])
def test_a_random_start_never_lands_in_a_gap(monkeypatch, duration):
    from app.backend.services import bt_session_service as bts

    gap, good = _unix("2024-03-05 09:30"), _unix("2025-03-10 09:30")
    picks = iter([gap, gap, good])
    monkeypatch.setattr(bts.random, "randint", lambda lo, hi: next(picks))
    body = {"random_start": True, **({"random_duration_seconds": duration} if duration else {})}
    r = _create(**body)
    assert r.status_code == 200 and r.json()["start_time"] == good
