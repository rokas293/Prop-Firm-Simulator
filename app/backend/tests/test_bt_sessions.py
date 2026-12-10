from __future__ import annotations

import base64

import pandas as pd
import pytest

from propbt.config import load_data_paths


def _skip_if_no_mes_data():
    paths = load_data_paths()
    if "MES" not in paths or not paths["MES"].exists():
        pytest.skip("MES data file not present")


@pytest.fixture()
def bt_client(client, tmp_path, monkeypatch):
    """The shared `client` fixture (conftest.py) already points
    PROPBT_RUNS_DIR at a fixture run bundle unrelated to sessions -- this
    additionally isolates bt-sessions storage to its own tmp dir, read
    fresh per request (get_bt_sessions_dir), so tests never touch the
    real bt_sessions/ directory."""
    monkeypatch.setenv("PROPBT_BT_SESSIONS_DIR", str(tmp_path / "bt_sessions"))
    return client


def _valid_start_time() -> int:
    return int(pd.Timestamp("2025-03-10 14:30:00", tz="UTC").timestamp())


def _create(bt_client, **overrides):
    body = {
        "instrument": "MES",
        "base_timeframe": "5min",
        "start_time": _valid_start_time(),
        "starting_balance": 50000.0,
        "risk_per_trade_percent": 1.0,
        "quick_quantity": 1,
        "commission_per_contract": 1.3,
    }
    body.update(overrides)
    return bt_client.post("/api/bt-sessions", json=body)


@pytest.mark.needs_data
def test_create_session_defaults_and_shape(bt_client):
    _skip_if_no_mes_data()
    r = _create(bt_client)
    assert r.status_code == 200
    data = r.json()
    assert data["instrument"] == "MES"
    assert data["base_timeframe"] == "5min"
    assert data["status"] == "active"
    assert data["start_time"] == _valid_start_time()
    # A freshly created session's cursor sits exactly on its own anchor --
    # nothing has replayed yet.
    assert data["cursor_time"] == data["start_time"]
    assert data["account"]["starting_balance"] == 50000.0
    assert data["account"]["balance"] == 50000.0
    assert data["account"]["risk_per_trade_percent"] == 1.0
    assert data["account"]["risk_per_trade_usd"] is None
    assert data["id"]


@pytest.mark.needs_data
def test_create_session_rejects_instrument_outside_mnq_mes(bt_client):
    _skip_if_no_mes_data()
    r = _create(bt_client, instrument="ZN")
    assert r.status_code == 400
    r2 = _create(bt_client, instrument="EURUSD")
    assert r2.status_code == 400


@pytest.mark.needs_data
def test_create_session_rejects_bad_timeframe(bt_client):
    _skip_if_no_mes_data()
    # 30min is a real timeframe since G5; a timeframe below 1m or off the grid is not.
    for bad in ("7min", "30s", "1D"):
        assert _create(bt_client, base_timeframe=bad).status_code == 400
    assert _create(bt_client, base_timeframe="30min").status_code == 200


@pytest.mark.needs_data
def test_create_session_rejects_start_time_outside_data_range(bt_client):
    _skip_if_no_mes_data()
    r = _create(bt_client, start_time=0)  # 1970 -- long before any real data
    assert r.status_code == 400


@pytest.mark.needs_data
def test_create_session_requires_start_time_or_random(bt_client):
    _skip_if_no_mes_data()
    r = _create(bt_client, start_time=None, random_start=False)
    assert r.status_code == 400


@pytest.mark.needs_data
def test_create_session_random_start_lands_inside_data_range(bt_client):
    _skip_if_no_mes_data()
    from app.backend.services import bar_service

    lo, hi = bar_service.get_instrument_range("MES", data_version=1)
    r = _create(bt_client, start_time=None, random_start=True)
    assert r.status_code == 200
    data = r.json()
    assert lo <= data["start_time"] <= hi
    assert data["cursor_time"] == data["start_time"]


@pytest.mark.needs_data
def test_create_session_rejects_both_risk_fields_set(bt_client):
    _skip_if_no_mes_data()
    r = _create(bt_client, risk_per_trade_percent=1.0, risk_per_trade_usd=500.0)
    assert r.status_code == 400


@pytest.mark.needs_data
def test_create_session_rejects_neither_risk_field_set(bt_client):
    _skip_if_no_mes_data()
    r = _create(bt_client, risk_per_trade_percent=None)
    assert r.status_code == 400


@pytest.mark.needs_data
def test_get_session_roundtrips(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    r = bt_client.get(f"/api/bt-sessions/{created['id']}")
    assert r.status_code == 200
    assert r.json() == created


def test_get_unknown_session_404(bt_client):
    r = bt_client.get("/api/bt-sessions/does-not-exist")
    assert r.status_code == 404


@pytest.mark.needs_data
def test_list_sessions_excludes_archived_by_default(bt_client):
    _skip_if_no_mes_data()
    a = _create(bt_client).json()
    b = _create(bt_client).json()
    bt_client.post(f"/api/bt-sessions/{a['id']}/archive")

    r = bt_client.get("/api/bt-sessions")
    assert r.status_code == 200
    ids = {s["id"] for s in r.json()}
    assert ids == {b["id"]}

    r_all = bt_client.get("/api/bt-sessions", params={"include_archived": True})
    ids_all = {s["id"] for s in r_all.json()}
    assert ids_all == {a["id"], b["id"]}


@pytest.mark.needs_data
def test_list_sessions_shape_includes_account_for_the_list_ui(bt_client):
    _skip_if_no_mes_data()
    _create(bt_client)
    r = bt_client.get("/api/bt-sessions")
    assert r.status_code == 200
    row = r.json()[0]
    for key in ("id", "instrument", "base_timeframe", "start_time", "cursor_time", "status", "account"):
        assert key in row
    assert "balance" in row["account"]


# --- the F1 verification scenario itself: create, "reload" (a fresh GET,
# simulating a new page load), resume (PATCH the cursor as replay steps
# forward), reload again, confirm the exact cursor/account state survives.

@pytest.mark.needs_data
def test_resume_restores_exact_cursor_and_account_state(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client, starting_balance=25000.0, quick_quantity=3).json()
    session_id = created["id"]

    # Simulate stepping replay forward a few bars, then reload before the
    # very last step to make sure an EARLIER save didn't leave a stale value.
    first_step_time = created["start_time"] + 5 * 60
    r1 = bt_client.patch(f"/api/bt-sessions/{session_id}/cursor", json={"cursor_time": first_step_time})
    assert r1.status_code == 200
    assert r1.json()["cursor_time"] == first_step_time

    # "Reload" -- a fresh GET must see the SAME cursor that was just saved,
    # not the original start_time.
    reloaded = bt_client.get(f"/api/bt-sessions/{session_id}").json()
    assert reloaded["cursor_time"] == first_step_time
    assert reloaded["account"]["starting_balance"] == 25000.0
    assert reloaded["quick_quantity"] == 3
    assert "default_contracts" not in reloaded["account"]

    # Advance further and confirm the SAVE -> RESUME round trip holds again
    # at a second, different cursor -- not just "whatever the first save was".
    second_step_time = created["start_time"] + 20 * 60
    bt_client.patch(f"/api/bt-sessions/{session_id}/cursor", json={"cursor_time": second_step_time})
    resumed_again = bt_client.get(f"/api/bt-sessions/{session_id}").json()
    assert resumed_again["cursor_time"] == second_step_time
    assert resumed_again["cursor_time"] != first_step_time
    # Account state (untouched by F1, no trading yet) is byte-identical
    # across every resume.
    assert resumed_again["account"] == created["account"]


@pytest.mark.needs_data
def test_update_cursor_rejects_time_before_session_start(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    r = bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": created["start_time"] - 3600},
    )
    assert r.status_code == 400


def test_update_cursor_unknown_session_404(bt_client):
    r = bt_client.patch("/api/bt-sessions/does-not-exist/cursor", json={"cursor_time": 0})
    assert r.status_code == 404


# --- FXR_SPEC.md phase F4's MUST-FIX: the open position and working
# orders persist WITH the session (via the same cursor PATCH), so a
# mid-trade reload restores them instead of silently losing the trade.

def _position_payload(**overrides):
    body = {
        "side": "long",
        "contracts": 2,
        "entry_price": 5010.0,
        "entry_time": _valid_start_time() + 600,
        "risk_usd": 500.0,
        "sl_price": 5000.0,
        "tp_price": 5030.0,
        # G8: the stop at the fill, kept even when sl_price later moves or is removed.
        "entry_sl_price": 5000.0,
        "entry_tp_price": 5030.0,
        "auto_breakeven": False,
        "trailing_points": None,
        "breakeven_r": None,
        "breakeven_points": None,
        "trade_key": None,
        "initial_contracts": None,
        "ghost_sl": None,
        "ghost_tp": None,
        "tags": [],
        "checklist": [],
        "journal_notes": "",
    }
    body.update(overrides)
    return body


def _working_order_payload(**overrides):
    body = {
        "id": "order-1",
        "side": "short",
        "order_type": "stop",
        "price": 4990.0,
        "contracts": 1,
        "sl_price": None,
        "tp_price": None,
        "risk_usd": 250.0,
        "placed_time": _valid_start_time() + 600,
        "auto_breakeven": False,
        "trailing_points": None,
        "breakeven_r": None,
        "breakeven_points": None,
        "tags": [],
        "checklist": [],
        "journal_notes": "",
        "journal_on_fill": False,
    }
    body.update(overrides)
    return body


@pytest.mark.needs_data
def test_fresh_session_starts_flat_with_no_position_or_orders(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    assert created["position"] is None
    assert created["working_orders"] == []


@pytest.mark.needs_data
def test_update_cursor_persists_position_and_survives_reload(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    cursor_time = created["start_time"] + 600
    r = bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": cursor_time, "position": _position_payload()},
    )
    assert r.status_code == 200
    # The server stamps the asset the position is in (the primary, here).
    assert r.json()["position"] == {**_position_payload(), "instrument": "MES"}

    # The actual "reload" check: a FRESH GET (simulating a new page load)
    # must see the exact same position, not just the PATCH's own response.
    reloaded = bt_client.get(f"/api/bt-sessions/{created['id']}").json()
    assert reloaded["position"] == {**_position_payload(), "instrument": "MES"}
    assert reloaded["cursor_time"] == cursor_time


@pytest.mark.needs_data
def test_update_cursor_persists_working_orders_and_survives_reload(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    cursor_time = created["start_time"] + 600
    bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": cursor_time, "working_orders": [_working_order_payload()]},
    )
    reloaded = bt_client.get(f"/api/bt-sessions/{created['id']}").json()
    assert reloaded["working_orders"] == [{**_working_order_payload(), "instrument": "MES"}]
    assert reloaded["position"] is None  # unaffected, still flat


@pytest.mark.needs_data
def test_update_cursor_with_no_position_field_clears_it_back_to_flat(bt_client):
    # Every cursor update carries the FULL current broker state (no partial
    # patch semantics) -- a step taken after closing out must clear a
    # previously-persisted position, not leave the stale one behind.
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    t1 = created["start_time"] + 300
    bt_client.patch(f"/api/bt-sessions/{created['id']}/cursor", json={"cursor_time": t1, "position": _position_payload()})
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["position"] is not None

    t2 = created["start_time"] + 600
    bt_client.patch(f"/api/bt-sessions/{created['id']}/cursor", json={"cursor_time": t2})
    reloaded = bt_client.get(f"/api/bt-sessions/{created['id']}").json()
    assert reloaded["position"] is None
    assert reloaded["working_orders"] == []
    assert reloaded["cursor_time"] == t2


@pytest.mark.needs_data
def test_update_cursor_position_carries_auto_breakeven_and_trailing_toggles(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    payload = _position_payload(auto_breakeven=True, trailing_points=8.0)
    bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": created["start_time"] + 300, "position": payload},
    )
    reloaded = bt_client.get(f"/api/bt-sessions/{created['id']}").json()
    assert reloaded["position"]["auto_breakeven"] is True
    assert reloaded["position"]["trailing_points"] == 8.0


@pytest.mark.needs_data
def test_update_cursor_carries_scalper_breakeven_trigger_on_position_and_order(bt_client):
    """G4: the Scalper's break-even trigger (an R multiple or a distance in
    points) is part of the trade and must survive a reload, or a reloaded
    position would silently fall back to the default +1R."""
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    url = f"/api/bt-sessions/{created['id']}/cursor"
    t = created["start_time"] + 300
    bt_client.patch(url, json={"cursor_time": t, "position": _position_payload(
        auto_breakeven=True, breakeven_r=1.5)})
    got = bt_client.get(f"/api/bt-sessions/{created['id']}").json()["position"]
    assert got["breakeven_r"] == 1.5 and got["breakeven_points"] is None

    bt_client.patch(url, json={"cursor_time": t, "position": None, "working_orders": [
        _working_order_payload(auto_breakeven=True, breakeven_points=3.5)]})
    got = bt_client.get(f"/api/bt-sessions/{created['id']}").json()["working_orders"][0]
    assert got["breakeven_points"] == 3.5 and got["breakeven_r"] is None


@pytest.mark.needs_data
def test_position_without_a_breakeven_trigger_loads_as_the_default(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    bt_client.patch(f"/api/bt-sessions/{created['id']}/cursor",
                    json={"cursor_time": created["start_time"] + 300, "position": _position_payload(auto_breakeven=True)})
    got = bt_client.get(f"/api/bt-sessions/{created['id']}").json()["position"]
    assert got["breakeven_r"] is None and got["breakeven_points"] is None


@pytest.mark.needs_data
def test_archive_session(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    r = bt_client.post(f"/api/bt-sessions/{created['id']}/archive")
    assert r.status_code == 200
    assert r.json()["status"] == "archived"

    # Archiving doesn't delete it -- still directly fetchable.
    r2 = bt_client.get(f"/api/bt-sessions/{created['id']}")
    assert r2.status_code == 200
    assert r2.json()["status"] == "archived"


def test_archive_unknown_session_404(bt_client):
    r = bt_client.post("/api/bt-sessions/does-not-exist/archive")
    assert r.status_code == 404


# --- FXR_SPEC.md phase F2: manual trades journaled from the sim broker.
# The frontend computes fills/pnl/r deterministically (chart/simBroker.ts's
# own mandatory test covers THAT); these tests cover the backend's job --
# durable storage plus the account-balance update -- not fill math.

def _manual_trade_body(**overrides):
    body = {
        "entry_time": _valid_start_time(),
        "exit_time": _valid_start_time() + 600,
        "instrument": "MES",
        "side": "long",
        "size_contracts": 1,
        "entry_price": 5000.0,
        "exit_price": 5010.0,
        "exit_type": "manual_close",
        "pnl_usd": 48.7,  # (5010-5000)*5*1 - commission(1.3)
        "r_multiple": 0.0974,
        "commission_usd": 1.3,
        "mae_points": 1.0,
        "mfe_points": 10.0,
        "mae_r": 0.02,
        "mfe_r": 0.2,
        "bars_held": 3,
    }
    body.update(overrides)
    return body


@pytest.mark.needs_data
def test_record_trade_journals_and_returns_trade_plus_session(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body())
    assert r.status_code == 200
    data = r.json()
    assert data["trade"]["trade_id"] == 1
    assert data["trade"]["session_id"] == session["id"]
    assert data["trade"]["source"] == "manual"
    assert data["trade"]["pnl_usd"] == 48.7
    assert data["session"]["account"]["balance"] == pytest.approx(50000.0 + 48.7)


@pytest.mark.needs_data
def test_record_trade_applies_net_pnl_to_balance_cumulatively(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client, starting_balance=10000.0).json()
    bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(pnl_usd=100.0))
    r2 = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(pnl_usd=-40.0))
    assert r2.json()["session"]["account"]["balance"] == pytest.approx(10000.0 + 100.0 - 40.0)

    fetched = bt_client.get(f"/api/bt-sessions/{session['id']}").json()
    assert fetched["account"]["balance"] == pytest.approx(10060.0)


@pytest.mark.needs_data
def test_record_trade_assigns_incrementing_trade_ids_per_session(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r1 = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body())
    r2 = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body())
    assert r1.json()["trade"]["trade_id"] == 1
    assert r2.json()["trade"]["trade_id"] == 2


@pytest.mark.needs_data
def test_record_trade_rejects_instrument_mismatch(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client, instrument="MES").json()
    r = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(instrument="MNQ"))
    assert r.status_code == 400


@pytest.mark.needs_data
def test_record_trade_rejects_bad_side(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(side="up"))
    assert r.status_code == 400


def test_record_trade_unknown_session_404(bt_client):
    r = bt_client.post("/api/bt-sessions/does-not-exist/trades", json=_manual_trade_body())
    assert r.status_code == 404


@pytest.mark.needs_data
def test_list_trades_empty_for_a_fresh_session(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.get(f"/api/bt-sessions/{session['id']}/trades")
    assert r.status_code == 200
    assert r.json() == []


@pytest.mark.needs_data
def test_list_trades_returns_them_in_recorded_order(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(pnl_usd=10.0))
    bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(pnl_usd=-5.0))
    r = bt_client.get(f"/api/bt-sessions/{session['id']}/trades")
    trades = r.json()
    assert [t["trade_id"] for t in trades] == [1, 2]
    assert [t["pnl_usd"] for t in trades] == [10.0, -5.0]


def test_list_trades_unknown_session_404(bt_client):
    r = bt_client.get("/api/bt-sessions/does-not-exist/trades")
    assert r.status_code == 404


@pytest.mark.needs_data
def test_record_trade_survives_reload(bt_client):
    # The F2 counterpart to F1's exact-cursor-resume test: a journaled
    # trade and the balance it produced must both still be there on a
    # fresh GET, not just in the POST's own response.
    _skip_if_no_mes_data()
    session = _create(bt_client, starting_balance=50000.0).json()
    bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body(pnl_usd=250.0))

    reloaded_session = bt_client.get(f"/api/bt-sessions/{session['id']}").json()
    assert reloaded_session["account"]["balance"] == pytest.approx(50250.0)

    reloaded_trades = bt_client.get(f"/api/bt-sessions/{session['id']}/trades").json()
    assert len(reloaded_trades) == 1
    assert reloaded_trades[0]["pnl_usd"] == 250.0


# --- FXR_SPEC.md section C, phase F5: journaling on top of the auto-logged
# trade -- notes/tags/setup_name/grade/screenshots, plus session-level notes.

@pytest.mark.needs_data
def test_fresh_trade_has_empty_journal_fields(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    assert trade["notes"] == ""
    assert trade["tags"] == []
    assert trade["setup_name"] is None
    assert trade["grade"] is None
    assert trade["screenshots"] == []


@pytest.mark.needs_data
def test_update_trade_journal_sets_notes_tags_grade_setup(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]

    r = bt_client.patch(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}",
        json={"notes": "Clean break & retest", "tags": ["break_retest", "news_continuation"], "setup_name": "Break & Retest", "grade": "A"},
    )
    assert r.status_code == 200
    updated = r.json()
    assert updated["notes"] == "Clean break & retest"
    assert updated["tags"] == ["break_retest", "news_continuation"]
    assert updated["setup_name"] == "Break & Retest"
    assert updated["grade"] == "A"


@pytest.mark.needs_data
def test_update_trade_journal_partial_patch_leaves_other_fields_untouched(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    bt_client.patch(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}",
        json={"notes": "First note", "tags": ["a"], "grade": "B"},
    )
    # A later PATCH that only sets the setup name must not null out the
    # notes/tags/grade set above -- exclude_unset, not exclude_none.
    r = bt_client.patch(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}",
        json={"setup_name": "Break & Retest"},
    )
    assert r.status_code == 200
    updated = r.json()
    assert updated["notes"] == "First note"
    assert updated["tags"] == ["a"]
    assert updated["grade"] == "B"
    assert updated["setup_name"] == "Break & Retest"


@pytest.mark.needs_data
def test_update_trade_journal_rejects_bad_grade(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    r = bt_client.patch(f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}", json={"grade": "Z"})
    assert r.status_code == 400


@pytest.mark.needs_data
def test_update_trade_journal_unknown_trade_404(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.patch(f"/api/bt-sessions/{session['id']}/trades/999", json={"notes": "x"})
    assert r.status_code == 404


def test_update_trade_journal_unknown_session_404(bt_client):
    r = bt_client.patch("/api/bt-sessions/does-not-exist/trades/1", json={"notes": "x"})
    assert r.status_code == 404


@pytest.mark.needs_data
def test_trade_journal_survives_reload(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    bt_client.patch(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}",
        json={"notes": "Survives reload", "tags": ["A-setup"], "grade": "A"},
    )
    reloaded = bt_client.get(f"/api/bt-sessions/{session['id']}/trades").json()
    assert reloaded[0]["notes"] == "Survives reload"
    assert reloaded[0]["tags"] == ["A-setup"]
    assert reloaded[0]["grade"] == "A"


# --- FXR_SPEC.md section C, phase F5: screenshots. Stored as their own file
# under the session's screenshots/ dir (never embedded in trades.json --
# see Screenshot's own comment on app/backend/models.py for why), served
# back through GET .../screenshots/{filename}.

# A real, tiny (1x1 transparent) PNG -- valid base64-encoded image bytes,
# not just an arbitrary string, since add_trade_screenshot actually decodes
# and writes it to disk.
_TINY_PNG_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
_TINY_PNG_DATA_URL = f"data:image/png;base64,{_TINY_PNG_B64}"


@pytest.mark.needs_data
def test_add_trade_screenshot_returns_trade_with_new_screenshot(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]

    r = bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "entry"},
    )
    assert r.status_code == 200
    updated = r.json()
    assert len(updated["screenshots"]) == 1
    shot = updated["screenshots"][0]
    assert shot["moment"] == "entry"
    assert "data_url" not in shot
    assert shot["url"].startswith(f"/api/bt-sessions/{session['id']}/screenshots/")


@pytest.mark.needs_data
def test_add_trade_screenshot_does_not_embed_bytes_in_trades_json(bt_client, tmp_path):
    # The whole point of moving screenshots to their own files: trades.json
    # itself must stay small, never growing with the image payload.
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "entry"},
    )
    trades_json = (tmp_path / "bt_sessions" / session["id"] / "trades.json").read_text(encoding="utf-8")
    assert _TINY_PNG_B64 not in trades_json
    screenshots_dir = tmp_path / "bt_sessions" / session["id"] / "screenshots"
    assert screenshots_dir.is_dir()
    assert len(list(screenshots_dir.iterdir())) == 1


@pytest.mark.needs_data
def test_add_trade_screenshot_rejects_non_image_data_url(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    r = bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots",
        json={"data_url": "not-a-data-url", "moment": "entry"},
    )
    assert r.status_code == 400


@pytest.mark.needs_data
def test_add_trade_screenshot_unknown_trade_404(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/999/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "entry"},
    )
    assert r.status_code == 404


def test_add_trade_screenshot_unknown_session_404(bt_client):
    r = bt_client.post(
        "/api/bt-sessions/does-not-exist/trades/1/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "entry"},
    )
    assert r.status_code == 404


@pytest.mark.needs_data
def test_get_screenshot_serves_the_actual_bytes(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    added = bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "entry"},
    ).json()
    url = added["screenshots"][0]["url"]

    r = bt_client.get(url)
    assert r.status_code == 200
    assert r.content == base64.b64decode(_TINY_PNG_B64)


@pytest.mark.needs_data
def test_get_screenshot_unknown_filename_404(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.get(f"/api/bt-sessions/{session['id']}/screenshots/does-not-exist.png")
    assert r.status_code == 404


@pytest.mark.needs_data
def test_delete_trade_screenshot_removes_it_and_the_file(bt_client, tmp_path):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    added = bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "entry"},
    ).json()
    screenshot_id = added["screenshots"][0]["id"]

    r = bt_client.delete(f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots/{screenshot_id}")
    assert r.status_code == 200
    assert r.json()["screenshots"] == []

    screenshots_dir = tmp_path / "bt_sessions" / session["id"] / "screenshots"
    assert list(screenshots_dir.iterdir()) == []


@pytest.mark.needs_data
def test_delete_trade_screenshot_unknown_id_404(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    r = bt_client.delete(f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots/does-not-exist")
    assert r.status_code == 404


@pytest.mark.needs_data
def test_screenshot_survives_reload(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    trade = bt_client.post(f"/api/bt-sessions/{session['id']}/trades", json=_manual_trade_body()).json()["trade"]
    added = bt_client.post(
        f"/api/bt-sessions/{session['id']}/trades/{trade['trade_id']}/screenshots",
        json={"data_url": _TINY_PNG_DATA_URL, "moment": "exit"},
    ).json()
    url = added["screenshots"][0]["url"]

    reloaded_trades = bt_client.get(f"/api/bt-sessions/{session['id']}/trades").json()
    assert reloaded_trades[0]["screenshots"][0]["url"] == url
    assert reloaded_trades[0]["screenshots"][0]["moment"] == "exit"
    r = bt_client.get(url)
    assert r.status_code == 200
    assert r.content == base64.b64decode(_TINY_PNG_B64)


@pytest.mark.needs_data
def test_fresh_session_has_no_notes(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    assert created["notes"] is None


@pytest.mark.needs_data
def test_update_session_notes_survives_reload(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    r = bt_client.patch(f"/api/bt-sessions/{session['id']}/notes", json={"notes": "Choppy overnight session, mostly fine."})
    assert r.status_code == 200
    assert r.json()["notes"] == "Choppy overnight session, mostly fine."

    reloaded = bt_client.get(f"/api/bt-sessions/{session['id']}").json()
    assert reloaded["notes"] == "Choppy overnight session, mostly fine."


def test_update_session_notes_unknown_session_404(bt_client):
    r = bt_client.patch("/api/bt-sessions/does-not-exist/notes", json={"notes": "x"})
    assert r.status_code == 404


# --- FXR_SPEC.md section F, phase F7b: the discipline lock ("no rewind past a
# placed trade"). Sessions live in the bt_client fixture's tmp dir.

def _patch_cursor(bt_client, session_id, cursor_time, **extra):
    return bt_client.patch(f"/api/bt-sessions/{session_id}/cursor", json={"cursor_time": cursor_time, **extra})


@pytest.mark.needs_data
def test_discipline_lock_defaults_off_and_is_reported(bt_client):
    _skip_if_no_mes_data()
    off = _create(bt_client).json()
    assert off["discipline_lock"] is False
    assert off["lock_floor_time"] is None
    on = _create(bt_client, discipline_lock=True).json()
    assert on["discipline_lock"] is True
    assert on["lock_floor_time"] is None


@pytest.mark.needs_data
def test_discipline_lock_allows_free_rewind_until_a_trade_is_placed(bt_client):
    _skip_if_no_mes_data()
    s = _create(bt_client, discipline_lock=True).json()
    t0 = s["start_time"]
    assert _patch_cursor(bt_client, s["id"], t0 + 1200).status_code == 200
    # Still flat -- stepping back (even to the anchor) is fine.
    r = _patch_cursor(bt_client, s["id"], t0 + 300)
    assert r.status_code == 200
    assert r.json()["lock_floor_time"] is None


@pytest.mark.needs_data
def test_discipline_lock_blocks_rewind_past_a_placed_position(bt_client):
    _skip_if_no_mes_data()
    s = _create(bt_client, discipline_lock=True).json()
    placed_at = s["start_time"] + 900
    r = _patch_cursor(bt_client, s["id"], placed_at, position=_position_payload())
    assert r.status_code == 200
    assert r.json()["lock_floor_time"] == placed_at

    # Forward and same-bar saves are fine; anything before the floor is refused.
    assert _patch_cursor(bt_client, s["id"], placed_at + 300, position=_position_payload()).status_code == 200
    assert _patch_cursor(bt_client, s["id"], placed_at).status_code == 200
    back = _patch_cursor(bt_client, s["id"], placed_at - 300)
    assert back.status_code == 400
    assert "discipline lock" in back.json()["detail"]
    # Refused means unchanged on disk.
    assert bt_client.get(f"/api/bt-sessions/{s['id']}").json()["cursor_time"] == placed_at


@pytest.mark.needs_data
def test_discipline_lock_floor_survives_cancelling_a_working_order(bt_client):
    _skip_if_no_mes_data()
    s = _create(bt_client, discipline_lock=True).json()
    placed_at = s["start_time"] + 600
    order = {
        "id": "o1", "side": "long", "order_type": "limit", "price": 5000.0, "contracts": 1,
        "sl_price": None, "tp_price": None, "risk_usd": None, "placed_time": placed_at,
    }
    assert _patch_cursor(bt_client, s["id"], placed_at, working_orders=[order]).json()["lock_floor_time"] == placed_at
    # Cancelled (no order, no position) -- the floor stays: the trade was placed.
    after_cancel = _patch_cursor(bt_client, s["id"], placed_at + 300).json()
    assert after_cancel["lock_floor_time"] == placed_at
    assert _patch_cursor(bt_client, s["id"], placed_at - 300).status_code == 400


@pytest.mark.needs_data
def test_session_without_discipline_lock_can_always_rewind(bt_client):
    _skip_if_no_mes_data()
    s = _create(bt_client).json()
    placed_at = s["start_time"] + 900
    assert _patch_cursor(bt_client, s["id"], placed_at, position=_position_payload()).json()["lock_floor_time"] is None
    assert _patch_cursor(bt_client, s["id"], s["start_time"]).status_code == 200


# --- FXR_V2_SPEC.md G1: assets[], end_date, quick_quantity, v1 migration.

@pytest.mark.needs_data
def test_create_session_v2_fields_default_and_roundtrip(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client, name="  London reps  ", quick_quantity=2).json()
    assert created["name"] == "London reps"
    assert created["assets"] == ["MES"] and created["instrument"] == "MES"
    assert created["quick_quantity"] == 2
    assert created["end_date"] is None
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json() == created


@pytest.mark.needs_data
def test_create_session_accepts_assets_and_picks_the_primary(bt_client):
    _skip_if_no_mes_data()
    body = {"base_timeframe": "5min", "start_time": _valid_start_time(), "assets": ["MNQ", "MES"], "instrument": "MES"}
    r = bt_client.post("/api/bt-sessions", json=body)
    assert r.status_code == 200
    assert r.json()["assets"] == ["MES", "MNQ"] and r.json()["instrument"] == "MES"
    # assets alone: the first is primary.
    r2 = bt_client.post("/api/bt-sessions", json={"base_timeframe": "5min", "start_time": _valid_start_time(), "assets": ["MES"]})
    assert r2.status_code == 200 and r2.json()["instrument"] == "MES"


@pytest.mark.parametrize("extra", [{"assets": ["ZN"]}, {"assets": ["MES", "MES"]}, {"assets": ["MES"], "instrument": "MNQ"}, {"assets": []}])
def test_create_session_rejects_bad_assets(bt_client, extra):
    body = {"base_timeframe": "5min", "start_time": _valid_start_time(), **extra}
    assert bt_client.post("/api/bt-sessions", json=body).status_code == 400


@pytest.mark.needs_data
def test_create_session_rejects_end_date_not_after_start_or_with_random_start(bt_client):
    _skip_if_no_mes_data()
    start = _valid_start_time()
    assert _create(bt_client, end_date=start).status_code == 400
    assert _create(bt_client, end_date=start - 60).status_code == 400
    assert _create(bt_client, random_start=True, end_date=start + 3600).status_code == 400
    assert _create(bt_client, end_date=start + 3600).status_code == 200


@pytest.mark.needs_data
def test_cursor_cannot_pass_end_date(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client, end_date=_valid_start_time() + 3600).json()
    url = f"/api/bt-sessions/{created['id']}/cursor"
    assert bt_client.patch(url, json={"cursor_time": created["end_date"]}).status_code == 200
    r = bt_client.patch(url, json={"cursor_time": created["end_date"] + 300})
    assert r.status_code == 400 and "end_date" in r.json()["detail"]
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["cursor_time"] == created["end_date"]


@pytest.mark.needs_data
def test_update_settings_persists_quick_quantity_and_name(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    url = f"/api/bt-sessions/{created['id']}/settings"
    r = bt_client.patch(url, json={"quick_quantity": 4})
    assert r.status_code == 200 and r.json()["quick_quantity"] == 4 and r.json()["name"] is None
    # A name-only patch leaves the quantity alone.
    r = bt_client.patch(url, json={"name": "Opening drive"})
    assert r.json()["name"] == "Opening drive" and r.json()["quick_quantity"] == 4
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["quick_quantity"] == 4
    assert bt_client.patch(url, json={"quick_quantity": 0}).status_code == 400
    assert bt_client.patch("/api/bt-sessions/nope/settings", json={"quick_quantity": 1}).status_code == 404


@pytest.mark.needs_data
def test_update_settings_quick_quantity_respects_the_prop_cap(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client, prop_ruleset="topstep_50k").json()
    url = f"/api/bt-sessions/{created['id']}/settings"
    # R2: Topstep's 5 minis or 50 micros, and this session trades micros
    assert bt_client.patch(url, json={"quick_quantity": 50}).status_code == 200
    over = bt_client.patch(url, json={"quick_quantity": 51})
    assert over.status_code == 400 and "limit of 5 minis or 50 micros" in over.json()["detail"]


def test_v1_session_json_is_migrated_without_data_loss(bt_client, tmp_path):
    """A pre-v2 session.json (no assets/end_date/quick_quantity/name, and
    default_contracts on the account) loads with its contract count carried
    to quick_quantity, its instrument as the asset list, and every other
    field -- including an open position and the discipline lock -- intact."""
    import json
    sid = "20250101T000000Z_legacy01"
    d = tmp_path / "bt_sessions" / sid
    d.mkdir(parents=True)
    v1 = {
        "id": sid, "instrument": "MNQ", "base_timeframe": "5min", "start_time": 1741615800,
        "created_at": "2025-03-10T14:30:00+00:00", "updated_at": "2025-03-10T15:00:00+00:00",
        "cursor_time": 1741619400, "status": "active",
        "account": {
            "id": "acct1", "starting_balance": 50000.0, "balance": 50123.5, "currency": "USD",
            "risk_per_trade_percent": 1.0, "risk_per_trade_usd": None, "default_contracts": 3,
            "commission_per_contract": 1.3, "prop_ruleset": "topstep_50k", "max_contracts": 5,
        },
        "settings": {"random_start": False}, "discipline_lock": True, "lock_floor_time": 1741617000,
        "position": {"side": "long", "contracts": 3, "entry_price": 20000.25, "entry_time": 1741617000,
                     "risk_usd": 500.0, "sl_price": 19990.0, "tp_price": 20030.0, "auto_breakeven": True, "trailing_points": None},
        "working_orders": [], "notes": "keep an eye on the open",
    }
    (d / "session.json").write_text(json.dumps(v1), encoding="utf-8")

    got = bt_client.get(f"/api/bt-sessions/{sid}").json()
    assert got["quick_quantity"] == 3
    assert got["assets"] == ["MNQ"] and got["instrument"] == "MNQ"
    assert got["end_date"] is None and got["name"] is None
    assert "default_contracts" not in got["account"]
    assert got["account"]["balance"] == 50123.5 and got["account"]["prop_ruleset"] == "topstep_50k"
    assert got["position"]["entry_price"] == 20000.25 and got["position"]["auto_breakeven"] is True
    # G5: the cursor and the lock floor count in 1m bars now -- a v1 5min
    # session's "bar open" is that bar's last minute (+4m), so it shows what it did.
    assert got["discipline_lock"] is True and got["lock_floor_time"] == 1741617000 + 240
    assert got["cursor_time"] == 1741619400 + 240
    assert got["notes"] == "keep an eye on the open"
    # It also appears in the list, and a later write persists the v2 shape.
    assert any(s["id"] == sid and s["quick_quantity"] == 3 for s in bt_client.get("/api/bt-sessions").json())
    bt_client.patch(f"/api/bt-sessions/{sid}/notes", json={"notes": "edited"})
    on_disk = json.loads((d / "session.json").read_text(encoding="utf-8"))
    assert on_disk["quick_quantity"] == 3 and on_disk["assets"] == ["MNQ"] and "default_contracts" not in on_disk["account"]


# --- FXR_V2_SPEC.md 3.6 (G2): partial exits stay ONE trade with several exits.

def _slice_body(**overrides):
    # A 3-contract long entered at 5000 (risk $300 => $100/contract); this body
    # is one exit slice, journaled under the position's trade_key.
    body = _manual_trade_body(
        entry_price=5000.0,
        exit_price=5010.0,
        size_contracts=1,
        pnl_usd=49.0,  # 10pts * $5 - $1 commission
        commission_usd=1.0,
        r_multiple=0.49,
        mae_points=2.0,
        mfe_points=10.0,
        mae_r=0.1,
        mfe_r=0.5,
        bars_held=3,
        trade_key="pos-1",
        initial_contracts=3,
        risk_usd=100.0,
    )
    body.update(overrides)
    return body


@pytest.mark.needs_data
def test_partial_exits_merge_into_one_trade_with_summed_pnl_and_weighted_exit(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client, risk_per_trade_percent=0.6).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    t0 = _manual_trade_body()["exit_time"]
    first = bt_client.post(base, json=_slice_body(exit_time=t0)).json()
    # Second exit: the other 2 contracts 20pts higher.
    second = bt_client.post(
        base,
        json=_slice_body(
            exit_time=t0 + 300, exit_price=5020.0, size_contracts=2, pnl_usd=198.0, commission_usd=2.0,
            risk_usd=200.0, mae_points=1.0, mfe_points=22.0, mae_r=0.05, mfe_r=1.1, bars_held=6,
            exit_type="take_profit",
        ),
    ).json()

    assert first["trade"]["trade_id"] == second["trade"]["trade_id"] == 1
    trades = bt_client.get(base).json()
    assert len(trades) == 1
    t = trades[0]
    assert t["size_contracts"] == 3  # the size at entry
    assert [e["contracts"] for e in t["exits"]] == [1, 2]
    assert t["pnl_usd"] == pytest.approx(49.0 + 198.0)
    assert t["commission_usd"] == pytest.approx(3.0)
    assert t["exit_price"] == pytest.approx((5010 * 1 + 5020 * 2) / 3)
    assert t["exit_time"] == t0 + 300
    assert t["exit_type"] == "take_profit"
    assert t["r_multiple"] == pytest.approx((49.0 + 198.0) / 300.0)  # total P&L over the whole entry risk
    assert t["mae_points"] == 2.0  # deepest excursion across the hold
    assert t["mfe_points"] == 22.0
    assert t["bars_held"] == 6


@pytest.mark.needs_data
def test_each_partial_exit_hits_the_balance_once(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    start = session["account"]["balance"]
    r1 = bt_client.post(base, json=_slice_body()).json()
    assert r1["session"]["account"]["balance"] == pytest.approx(start + 49.0)
    r2 = bt_client.post(base, json=_slice_body(size_contracts=2, pnl_usd=198.0, risk_usd=200.0)).json()
    assert r2["session"]["account"]["balance"] == pytest.approx(start + 49.0 + 198.0)


@pytest.mark.needs_data
def test_partial_exits_merge_regardless_of_arrival_order(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    t0 = _manual_trade_body()["exit_time"]
    # The LATER exit lands first (two journal calls racing).
    bt_client.post(base, json=_slice_body(exit_time=t0 + 300, exit_price=5020.0, size_contracts=2, pnl_usd=198.0, risk_usd=200.0, exit_type="take_profit"))
    bt_client.post(base, json=_slice_body(exit_time=t0))
    t = bt_client.get(base).json()[0]
    assert t["exit_time"] == t0 + 300
    assert t["exit_type"] == "take_profit"
    assert t["pnl_usd"] == pytest.approx(247.0)


@pytest.mark.needs_data
def test_exit_beyond_the_entry_size_is_refused(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    bt_client.post(base, json=_slice_body(size_contracts=2, risk_usd=200.0))
    r = bt_client.post(base, json=_slice_body(size_contracts=2, risk_usd=200.0))
    assert r.status_code == 400
    assert len(bt_client.get(base).json()) == 1


@pytest.mark.needs_data
def test_trades_without_a_key_stay_separate_and_legacy_shape_holds(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    bt_client.post(base, json=_manual_trade_body(pnl_usd=10.0))
    bt_client.post(base, json=_manual_trade_body(pnl_usd=20.0))
    trades = bt_client.get(base).json()
    assert [t["pnl_usd"] for t in trades] == [10.0, 20.0]
    assert all(len(t["exits"]) == 1 for t in trades)


@pytest.mark.needs_data
def test_position_roundtrips_trade_key_initial_size_and_ghosts(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    payload = _position_payload(trade_key="k1", initial_contracts=4, ghost_sl=4990.0, ghost_tp=None, sl_price=None, tp_price=None)
    r = bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": created["start_time"] + 600, "position": payload},
    )
    assert r.json()["position"] == {**payload, "instrument": "MES"}
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["position"] == {**payload, "instrument": "MES"}


# --- FXR_V2_SPEC.md 3.5 (G3): the Place Order dialog's session checklist, and
# the tags / ticked rules / journal draft that ride on an order and its position
# until the trade is journaled.

@pytest.mark.needs_data
def test_checklist_defaults_empty_and_roundtrips_cleaned(bt_client):
    _skip_if_no_mes_data()
    assert _create(bt_client).json()["checklist"] == []
    created = _create(bt_client, checklist=["  Trend aligned  ", "", "Trend aligned", "Stop under swing low"]).json()
    assert created["checklist"] == ["Trend aligned", "Stop under swing low"]
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["checklist"] == created["checklist"]


@pytest.mark.needs_data
def test_checklist_is_bounded(bt_client):
    _skip_if_no_mes_data()
    assert _create(bt_client, checklist=["x" * 201]).status_code == 400
    assert _create(bt_client, checklist=[f"rule {i}" for i in range(31)]).status_code == 400
    assert _create(bt_client, checklist=[f"rule {i}" for i in range(30)]).status_code == 200


@pytest.mark.needs_data
def test_update_settings_replaces_the_checklist_and_leaves_the_rest(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client, quick_quantity=3, checklist=["a"]).json()
    url = f"/api/bt-sessions/{created['id']}/settings"
    r = bt_client.patch(url, json={"checklist": ["b", "c"]})
    assert r.status_code == 200 and r.json()["checklist"] == ["b", "c"] and r.json()["quick_quantity"] == 3
    # A patch that does not mention it leaves it alone; an empty list clears it.
    assert bt_client.patch(url, json={"name": "n"}).json()["checklist"] == ["b", "c"]
    assert bt_client.patch(url, json={"checklist": []}).json()["checklist"] == []


def test_v1_session_without_a_checklist_loads_with_an_empty_one(bt_client, tmp_path):
    import json
    sid = "20250101T000000Z_nochecklist"
    d = tmp_path / "bt_sessions" / sid
    d.mkdir(parents=True)
    (d / "session.json").write_text(
        json.dumps({
            "id": sid, "instrument": "MES", "base_timeframe": "5min", "start_time": 1741615800,
            "created_at": "2025-03-10T14:30:00+00:00", "updated_at": "2025-03-10T15:00:00+00:00",
            "cursor_time": 1741615800, "status": "active",
            "account": {"id": "a", "starting_balance": 50000.0, "balance": 50000.0, "currency": "USD",
                        "risk_per_trade_percent": 1.0, "risk_per_trade_usd": None, "commission_per_contract": 1.3},
            "position": None, "working_orders": [],
        }),
        encoding="utf-8",
    )
    assert bt_client.get(f"/api/bt-sessions/{sid}").json()["checklist"] == []


@pytest.mark.needs_data
def test_working_order_roundtrips_dialog_choices(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    order = _working_order_payload(
        auto_breakeven=True, tags=["breakout", "A+"], checklist=["Trend aligned"], journal_notes="waiting for the retest",
        journal_on_fill=True,
    )
    bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": created["start_time"] + 600, "working_orders": [order]},
    )
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["working_orders"] == [{**order, "instrument": "MES"}]


@pytest.mark.needs_data
def test_position_roundtrips_tags_checklist_and_journal_draft(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    payload = _position_payload(trade_key="k2", tags=["reversal"], checklist=["Stop under swing low"], journal_notes="thesis")
    bt_client.patch(
        f"/api/bt-sessions/{created['id']}/cursor",
        json={"cursor_time": created["start_time"] + 600, "position": payload},
    )
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["position"] == {**payload, "instrument": "MES"}


@pytest.mark.needs_data
def test_record_trade_stores_dialog_tags_checklist_and_notes_on_the_new_trade(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    r = bt_client.post(base, json=_slice_body(tags=["breakout"], checklist=["Trend aligned"], notes="thesis: retest"))
    assert r.status_code == 200
    t = bt_client.get(base).json()[0]
    assert t["tags"] == ["breakout"] and t["checklist"] == ["Trend aligned"] and t["notes"] == "thesis: retest"
    # A later exit of the same position does not overwrite them.
    bt_client.post(base, json=_slice_body(size_contracts=2, pnl_usd=198.0, risk_usd=200.0, tags=["other"], notes="late"))
    t = bt_client.get(base).json()[0]
    assert t["tags"] == ["breakout"] and t["notes"] == "thesis: retest"


@pytest.mark.needs_data
def test_fresh_trade_has_no_checklist(bt_client):
    _skip_if_no_mes_data()
    session = _create(bt_client).json()
    base = f"/api/bt-sessions/{session['id']}/trades"
    bt_client.post(base, json=_manual_trade_body())
    assert bt_client.get(base).json()[0]["checklist"] == []


# --- G4: Scalper Mode settings + armed state persist WITH the session -----------

def _scalper(**overrides):
    body = {"armed": True, "sl_on": True, "sl_value": 60, "sl_unit": "ticks", "tp_on": True, "tp_value": 3,
            "tp_unit": "r", "be_on": True, "be_mode": "ticks", "be_value": 8}
    body.update(overrides)
    return body


@pytest.mark.needs_data
def test_a_new_session_has_no_scalper_config_until_one_is_saved(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    assert created["scalper"] is None


@pytest.mark.needs_data
def test_update_settings_persists_scalper_and_survives_reload(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    url = f"/api/bt-sessions/{created['id']}/settings"
    r = bt_client.patch(url, json={"scalper": _scalper()})
    assert r.status_code == 200 and r.json()["scalper"] == _scalper()
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["scalper"] == _scalper()
    # Only what is sent changes: the quantity edit leaves Scalper alone, and vice versa.
    bt_client.patch(url, json={"quick_quantity": 3})
    got = bt_client.get(f"/api/bt-sessions/{created['id']}").json()
    assert got["scalper"] == _scalper() and got["quick_quantity"] == 3
    bt_client.patch(url, json={"scalper": _scalper(armed=False)})
    got = bt_client.get(f"/api/bt-sessions/{created['id']}").json()
    assert got["scalper"]["armed"] is False and got["quick_quantity"] == 3


@pytest.mark.needs_data
def test_scalper_is_per_session(bt_client):
    _skip_if_no_mes_data()
    a = _create(bt_client).json()
    b = _create(bt_client).json()
    bt_client.patch(f"/api/bt-sessions/{a['id']}/settings", json={"scalper": _scalper()})
    assert bt_client.get(f"/api/bt-sessions/{b['id']}").json()["scalper"] is None


@pytest.mark.needs_data
def test_scalper_break_even_is_dropped_without_a_stop(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    r = bt_client.patch(f"/api/bt-sessions/{created['id']}/settings",
                        json={"scalper": _scalper(sl_on=False, tp_unit="ticks", be_on=True)})
    assert r.status_code == 200 and r.json()["scalper"]["be_on"] is False and r.json()["scalper"]["sl_on"] is False


@pytest.mark.needs_data
def test_scalper_rejects_impossible_values_and_units(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    url = f"/api/bt-sessions/{created['id']}/settings"
    for bad in (_scalper(sl_value=0), _scalper(tp_value=-1), _scalper(be_value=0), _scalper(sl_unit="furlongs"),
                _scalper(tp_unit="usd"), _scalper(be_mode="usd")):
        assert bt_client.patch(url, json={"scalper": bad}).status_code == 422, bad
    assert bt_client.get(f"/api/bt-sessions/{created['id']}").json()["scalper"] is None


@pytest.mark.needs_data
def test_scalper_can_be_cleared_back_to_defaults(bt_client):
    _skip_if_no_mes_data()
    created = _create(bt_client).json()
    url = f"/api/bt-sessions/{created['id']}/settings"
    bt_client.patch(url, json={"scalper": _scalper()})
    assert bt_client.patch(url, json={"scalper": None}).json()["scalper"] is None


# --- FXR_V2_SPEC.md section 5 (G5): the chart timeframe and the step size are
# their own settings; the cursor counts in 1m bars; v1 sessions keep behaving.

@pytest.mark.needs_data
def test_a_new_session_charts_and_steps_by_its_base_timeframe_by_default(bt_client):
    _skip_if_no_mes_data()
    data = _create(bt_client).json()
    assert data["chart_timeframe"] == "5min" and data["step_size"] == "5min"
    assert data["cursor_time"] == data["start_time"]


@pytest.mark.needs_data
def test_a_session_can_be_created_with_its_own_chart_timeframe_and_step_size(bt_client):
    _skip_if_no_mes_data()
    data = _create(bt_client, base_timeframe="5min", chart_timeframe="1h", step_size="1min").json()
    assert data["chart_timeframe"] == "1h" and data["step_size"] == "1min" and data["base_timeframe"] == "5min"


@pytest.mark.needs_data
@pytest.mark.parametrize("field", ["chart_timeframe", "step_size"])
def test_create_rejects_a_timeframe_below_1m_or_unknown(bt_client, field):
    _skip_if_no_mes_data()
    for bad in ("30s", "7min", "1D", "bogus"):
        assert _create(bt_client, **{field: bad}).status_code == 400


@pytest.mark.needs_data
def test_update_settings_persists_chart_timeframe_and_step_size_and_survives_reload(bt_client):
    _skip_if_no_mes_data()
    sid = _create(bt_client).json()["id"]
    r = bt_client.patch(f"/api/bt-sessions/{sid}/settings", json={"chart_timeframe": "1h", "step_size": "1min"})
    assert r.status_code == 200
    got = bt_client.get(f"/api/bt-sessions/{sid}").json()
    assert got["chart_timeframe"] == "1h" and got["step_size"] == "1min" and got["base_timeframe"] == "5min"
    # Only what is sent changes.
    bt_client.patch(f"/api/bt-sessions/{sid}/settings", json={"step_size": "15min"})
    got = bt_client.get(f"/api/bt-sessions/{sid}").json()
    assert got["chart_timeframe"] == "1h" and got["step_size"] == "15min"


@pytest.mark.needs_data
def test_update_settings_rejects_a_bad_or_cleared_timeframe(bt_client):
    _skip_if_no_mes_data()
    sid = _create(bt_client).json()["id"]
    assert bt_client.patch(f"/api/bt-sessions/{sid}/settings", json={"step_size": "30s"}).status_code == 400
    assert bt_client.patch(f"/api/bt-sessions/{sid}/settings", json={"chart_timeframe": None}).status_code == 400


def _write_v1_session(tmp_path, sid, base_timeframe, cursor_time, **extra):
    import json
    d = tmp_path / "bt_sessions" / sid
    d.mkdir(parents=True)
    body = {
        "id": sid, "instrument": "MES", "base_timeframe": base_timeframe, "start_time": 1741615800,
        "created_at": "2025-03-10T14:30:00+00:00", "updated_at": "2025-03-10T15:00:00+00:00",
        "cursor_time": cursor_time, "status": "active",
        "account": {"id": "a", "starting_balance": 50000.0, "balance": 50000.0, "currency": "USD",
                    "risk_per_trade_percent": 1.0, "risk_per_trade_usd": None, "commission_per_contract": 1.3},
        "position": None, "working_orders": [],
    }
    body.update(extra)
    (d / "session.json").write_text(json.dumps(body), encoding="utf-8")
    return d


@pytest.mark.parametrize(
    "base,old_cursor,new_cursor",
    [
        ("1min", 1741619400, 1741619400),  # a 1m session already counted in 1m bars
        ("5min", 1741619400, 1741619400 + 4 * 60),
        ("15min", 1741618800, 1741618800 + 14 * 60),
        ("1h", 1741618800, 1741618800 + 59 * 60),
    ],
)
def test_v1_session_defaults_to_its_old_base_timeframe_and_shows_the_same_state(bt_client, tmp_path, base, old_cursor, new_cursor):
    """The replay used to reveal whole BASE bars with the cursor at the last one's
    open time. In 1m terms that state is the bar's last minute -- so the migrated
    cursor reveals exactly the candles it did, and the step size is the old
    granularity (one base bar), so stepping behaves the same until it is lowered."""
    sid = f"20250101T000000Z_v1{base}"
    _write_v1_session(tmp_path, sid, base, old_cursor)
    got = bt_client.get(f"/api/bt-sessions/{sid}").json()
    assert got["step_size"] == base and got["chart_timeframe"] == base
    assert got["cursor_time"] == new_cursor


def test_the_cursor_migration_happens_once_not_on_every_read_or_write(bt_client, tmp_path):
    sid = "20250101T000000Z_once"
    d = _write_v1_session(tmp_path, sid, "5min", 1741619400)
    first = bt_client.get(f"/api/bt-sessions/{sid}").json()["cursor_time"]
    bt_client.patch(f"/api/bt-sessions/{sid}/notes", json={"notes": "persists the v2 shape"})
    assert bt_client.get(f"/api/bt-sessions/{sid}").json()["cursor_time"] == first == 1741619400 + 240
    import json
    assert json.loads((d / "session.json").read_text(encoding="utf-8"))["replay_version"] == 2
    bt_client.get(f"/api/bt-sessions/{sid}")
    assert bt_client.get("/api/bt-sessions").json()[0]["cursor_time"] == first


def test_the_migrated_cursor_never_passes_the_end_date(bt_client, tmp_path):
    sid = "20250101T000000Z_end"
    _write_v1_session(tmp_path, sid, "1h", 1741618800, end_date=1741618800 + 600)
    assert bt_client.get(f"/api/bt-sessions/{sid}").json()["cursor_time"] == 1741618800 + 600


def test_a_v1_session_can_still_be_stepped_and_saved_after_migration(bt_client, tmp_path):
    sid = "20250101T000000Z_step"
    _write_v1_session(tmp_path, sid, "5min", 1741619400)
    cursor = bt_client.get(f"/api/bt-sessions/{sid}").json()["cursor_time"]
    r = bt_client.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": cursor + 300, "working_orders": []})
    assert r.status_code == 200 and r.json()["cursor_time"] == cursor + 300
