"""R1: the server's cross-check of the daily lock. The browser's sim broker flattens at the bar the
limit is reached (chart/dailyLockRule.ts); a save that still carries a book while the account is
locked is refused, and a session from before R1 keeps the rules it was played under."""
from __future__ import annotations

import json

import pandas as pd
import pytest

from app.backend.services import bt_session_service as bts
from app.backend.tests.test_autopilot_parity import SYMBOL, _unix, api, create_session, mnq  # noqa: F401
from app.backend.tests.test_autopilot import _position, reopen

pytestmark = pytest.mark.needs_data

H = pd.Timedelta(hours=1)


def _setup(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + 4 * H].index
    sid = create_session(api, start, window[-1])["id"]
    i0 = 60
    price = float(mnq.loc[window[i0], "close"])
    return sid, window, i0, price


def _save(api, sid, t, positions):
    return api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": positions})


def test_a_book_held_through_the_lock_is_refused_and_a_flat_one_is_not(api, mnq):
    sid, window, i0, price = _setup(api, mnq)
    # 5 MNQ bought 120 points above the market: -$1,200 floating, past the $1,000 daily limit
    # (the max loss floor, $2,000 down, is not reached)
    held = [_position(window, i0, price + 120.0, "p1", contracts=5)]
    r = _save(api, sid, _unix(window[i0 + 1]), held)
    assert r.status_code == 400, r.text
    assert "daily loss limit reached" in r.json()["detail"] and "closed" in r.json()["detail"]
    assert _save(api, sid, _unix(window[i0 + 1]), []).status_code == 200      # flat: what the broker leaves


def test_a_loss_inside_the_limit_is_untouched(api, mnq):
    sid, window, i0, price = _setup(api, mnq)
    held = [_position(window, i0, price + 40.0, "p1", contracts=5)]           # -$400
    assert _save(api, sid, _unix(window[i0 + 1]), held).status_code == 200


def test_a_session_from_before_r1_keeps_its_rules(api, mnq):
    sid, window, i0, price = _setup(api, mnq)
    path = bts._session_dir(sid) / "session.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["engine_convention"] == 3
    del raw["engine_convention"]                                              # what an older file looks like
    path.write_text(json.dumps(raw), encoding="utf-8")
    held = [_position(window, i0, price + 120.0, "p1", contracts=5)]
    assert _save(api, sid, _unix(window[i0 + 1]), held).status_code == 200
