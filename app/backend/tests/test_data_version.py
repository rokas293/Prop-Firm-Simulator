"""Data version 2 (#47) through the API, on made-up bars: which file is served, what a session records, and that
a saved book cannot be carried across a contract switch. No market data."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from app.backend.services import bar_service
from propbt.data import rolls

SWITCH_DAY = dt.date(2025, 3, 18)                   # the new contract opens 2025-03-17 22:00 UTC


def _unix(t: str) -> int:
    return int(pd.Timestamp(t, tz="UTC").timestamp())


def _write(path, price: float) -> None:
    idx = pd.date_range("2025-03-17 00:00", "2025-03-18 20:00", freq="1min", tz="UTC", name="ts_event")
    frame = pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=idx)
    frame["volume"] = pd.array([100] * len(idx), dtype="uint64")
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path)


@pytest.fixture()
def data(client, tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PROPBT_BT_SESSIONS_DIR", str(tmp_path / "bt_sessions"))
    monkeypatch.setattr(bar_service, "_RAW_CACHE", {})
    monkeypatch.setattr(bar_service, "_TRADING_DAYS_CACHE", {})
    calendar = tmp_path / "roll_calendar.yaml"
    rolls.write_calendar({"MNQ": [rolls.Segment("MNQH5", dt.date(2025, 1, 2)), rolls.Segment("MNQM5", SWITCH_DAY)]},
                         calendar)
    monkeypatch.setattr(rolls, "CALENDAR_PATH", calendar)
    _write(tmp_path / "data" / "MNQ_1m.parquet", 100.0)
    return tmp_path / "data"


def _build_v2(data_dir) -> None:
    _write(data_dir / "v2" / "MNQ_1m.parquet", 130.0)
    (data_dir / "v2" / "manifest.json").write_text("{}")


def _bars(client, **extra):
    params = {"instrument": "MNQ", "tf": "1min", "from": _unix("2025-03-17 15:00"), "to": _unix("2025-03-17 15:05")}
    return client.get("/api/bars", params={**params, **extra})


def _create(client, **extra):
    body = {"instrument": "MNQ", "base_timeframe": "1min", "start_time": _unix("2025-03-17 20:00"),
            "starting_balance": 50000.0, "risk_per_trade_percent": 1.0, "quick_quantity": 1,
            "commission_per_contract": 1.3}
    return client.post("/api/bt-sessions", json={**body, **extra})


def _closes(response):
    assert response.status_code == 200, response.text
    return {bar["close"] for bar in response.json()}


def test_each_version_serves_its_own_file_and_version_1_is_the_default(client, data):
    assert _bars(client, data_version=2).status_code == 404           # not built
    _build_v2(data)
    assert _closes(_bars(client)) == {100.0}
    assert _closes(_bars(client, data_version=2)) == {130.0}


def test_a_session_records_its_version_and_gets_the_switches(client, data):
    _build_v2(data)
    old = _create(client).json()
    assert (old["data_version"], old["roll_switches"]) == (1, {})
    new = _create(client, data_version=2).json()
    assert new["data_version"] == 2
    assert new["roll_switches"]["MNQ"] == [{
        "close_time": _unix("2025-03-17 21:00"), "open_time": _unix("2025-03-17 22:00"),
        "from_contract": "MNQH5", "to_contract": "MNQM5",
    }]


def test_version_2_is_the_default_for_new_sessions_once_built_and_old_ones_keep_theirs(client, data, monkeypatch):
    from propbt.data import versions
    old = _create(client).json()                                       # made while the default was still 1
    monkeypatch.setattr(versions, "load_default_data_version", lambda: 2)
    assert _create(client).json()["data_version"] == 1                 # version 2 not built here: version 1
    _build_v2(data)
    fresh = _create(client).json()
    assert (fresh["data_version"], fresh["current_data_version"]) == (2, 2)
    assert _create(client, data_version=1).json()["data_version"] == 1  # still asked for by name
    kept = client.get(f"/api/bt-sessions/{old['id']}").json()
    assert (kept["data_version"], kept["current_data_version"], kept["roll_switches"]) == (1, 2, {})


def test_the_shipped_default_is_version_2():
    from propbt.config import load_default_data_version
    assert load_default_data_version() == 2


def _save(client, sid, cursor, **book):
    return client.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": _unix(cursor), **book})


POSITION = {"instrument": "MNQ", "side": "long", "contracts": 1, "entry_price": 130.0, "trade_key": "t1",
            "entry_time": _unix("2025-03-17 20:10")}
ORDER = {"id": "o1", "instrument": "MNQ", "side": "long", "order_type": "limit", "price": 90.0, "contracts": 1,
         "placed_time": _unix("2025-03-17 20:10")}


@pytest.mark.parametrize("book", [{"positions": [POSITION]}, {"working_orders": [ORDER]}], ids=["position", "order"])
def test_a_book_cannot_be_saved_across_the_switch(client, data, book):
    _build_v2(data)
    sid = _create(client, data_version=2).json()["id"]
    assert _save(client, sid, "2025-03-17 20:59", **book).status_code == 200
    refused = _save(client, sid, "2025-03-17 22:00", **book)
    assert refused.status_code == 400, refused.text
    assert "contract switch" in refused.json()["detail"]
    assert _save(client, sid, "2025-03-17 22:00").status_code == 200       # flat: what the broker leaves


def test_a_session_carries_the_flagged_data_days(client, data):
    flags = _create(client).json()["data_flags"]
    assert {"date": "2025-11-28", "kind": "gap"} in flags
    assert {"date": "2024-09-18", "kind": "degraded"} in flags


def test_a_version_1_session_keeps_its_book(client, data):
    sid = _create(client).json()["id"]
    assert _save(client, sid, "2025-03-17 22:00", positions=[POSITION]).status_code == 200
