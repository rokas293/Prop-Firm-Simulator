"""Vacuity ports: class (a) tests whose assertions can pass on an EMPTY premise, with the premise asserted.

The audit (tests/synthetic/audit.py, classification.json `vacuity`) found four class (a) backend tests whose key
assertion is permissive or a bare zero: it holds whether or not the thing it is about ever happened. The originals
stay as written and keep running; each port below is the same scenario with the premise made an assertion.

  * test_coupling::...daily_lock_never_refuses_an_exit_or_a_resting_order... only asserts HTTP 200s. They would also
    come back 200 if the daily lock never engaged. The port first proves the lock is in force (a NEW position is refused
    with the reason), then runs the original's saves.
  * test_daily_lock_flat::test_a_loss_inside_the_limit_is_untouched asserts a 200. It would also pass with no exposure at
    all. The port measures the float loss from the bars: real (> 0) and inside the $1,000 limit.
  * test_daily_lock_flat::test_a_session_from_before_r1_keeps_its_rules asserts a 200 for a book that "would be refused".
    The port measures that the loss is past the limit and shows a current-convention session refuses the same save.
  * test_prop_presets::test_archived_sessions_do_not_count_on_the_home_page asserts a zero. The port asserts the trade
    counts (1) before the archive, so the zero afterwards is the archive's doing.
"""
from __future__ import annotations

import json

import pytest

from app.backend.services import bt_session_service as bts
from app.backend.tests.synthetic.conftest import mnq, synthetic_env  # noqa: F401
from app.backend.tests.test_autopilot import _manual_trade, _position, save, window_of  # noqa: F401
from app.backend.tests.test_autopilot_parity import (  # noqa: F401
    SYMBOL,
    _unix,
    api,
    create_session,
    reopen,
)
from app.backend.tests.test_coupling import _as_before_r1
from app.backend.tests.test_daily_lock_flat import _save, _setup
from app.backend.tests.test_prop_presets import _create, _trade, bt_client  # noqa: F401
from propbt.config import load_contracts

pytestmark = pytest.mark.synthetic

LIMIT = 1000.0
POINT_VALUE = load_contracts()[SYMBOL].point_value


def _float_loss(mnq, window, i, entry, contracts):  # noqa: F811
    """Dollars a long `contracts` held from `entry` is under water at bar i's close, and at its adverse extreme."""
    bar = mnq.loc[window[i]]
    return (entry - float(bar["close"])) * POINT_VALUE * contracts, (entry - float(bar["low"])) * POINT_VALUE * contracts


def test_the_daily_lock_never_refuses_an_exit_or_a_resting_order_and_is_really_in_force(api, mnq):  # noqa: F811
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 8)
    sid = create_session(api, start, window[-1])["id"]
    _as_before_r1(sid)
    px = float(mnq.loc[window[10], "close"])
    wo = {"id": "early", "instrument": SYMBOL, "side": "long", "order_type": "limit", "price": px - 30.0, "contracts": 1,
          "placed_time": _unix(window[10])}
    assert api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[10]), "positions": [], "working_orders": [wo]}).status_code == 200
    held = _position(window, 11, px + 520.0, "big")
    for i in (11, 60):
        r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
            "cursor_time": _unix(window[i]), "positions": [held], "working_orders": [wo]})
        assert r.status_code == 200, r.text
    assert api.post(f"/api/bt-sessions/{sid}/trades",
                    json=_manual_trade(window, 11, 60, price=px + 520.0, pnl=-1050.0, mae=525.0, tid="big")).status_code == 200

    # PREMISE: the day is locked. A NEW position at this cursor is refused with the reason ...
    refused = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[61]), "positions": [_position(window, 61, px, "new")], "working_orders": []})
    assert refused.status_code == 400 and "daily loss limit reached" in refused.json()["detail"]
    # ... and so is a NEW working order
    new_wo = {"id": "late", "instrument": SYMBOL, "side": "long", "order_type": "limit", "price": px - 20.0,
              "contracts": 1, "placed_time": _unix(window[61])}
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[61]), "positions": [], "working_orders": [new_wo]})
    assert r.status_code == 400 and "daily loss limit reached" in r.json()["detail"]

    # the resting order placed BEFORE the lock fills during it: that save is not a new decision
    filled = _position(window, 61, px - 30.0, "early")
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[61]), "positions": [filled], "working_orders": []})
    assert r.status_code == 200, r.text


def test_a_loss_inside_the_limit_is_untouched_and_is_a_real_loss(api, mnq):  # noqa: F811
    sid, window, i0, price = _setup(api, mnq)
    entry = price + 40.0
    at_close, at_extreme = _float_loss(mnq, window, i0 + 1, entry, 5)
    assert 0.0 < at_close < LIMIT and at_extreme < LIMIT, (at_close, at_extreme)   # exposure exists and is inside the limit
    held = [_position(window, i0, entry, "p1", contracts=5)]
    assert _save(api, sid, _unix(window[i0 + 1]), held).status_code == 200


def test_a_session_from_before_r1_keeps_its_rules_where_a_current_one_refuses(api, mnq):  # noqa: F811
    sid, window, i0, price = _setup(api, mnq)
    entry = price + 120.0
    at_close, _ = _float_loss(mnq, window, i0 + 1, entry, 5)
    assert at_close > LIMIT, at_close                                          # past the daily limit, so the rule would bite
    held = [_position(window, i0, entry, "p1", contracts=5)]
    # a current (convention 3) session refuses it ...
    assert _save(api, sid, _unix(window[i0 + 1]), held).status_code == 400
    # ... and one saved before R1 keeps its own rules and accepts it
    path = bts._session_dir(sid) / "session.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["engine_convention"] == 3
    del raw["engine_convention"]
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert _save(api, sid, _unix(window[i0 + 1]), held).status_code == 200


def test_archived_sessions_do_not_count_on_the_home_page_and_did_before(bt_client, synthetic_env):  # noqa: F811
    sid = _create(bt_client).json()["id"]
    bts._write_trades(sid, [{**_trade(1, 0, 100.0), "session_id": sid}])
    assert bt_client.get("/api/bt-sessions/home").json()["kpis"]["trades"] == 1      # counted while active
    bt_client.post(f"/api/bt-sessions/{sid}/archive")
    assert bt_client.get("/api/bt-sessions/home").json()["kpis"]["trades"] == 0
