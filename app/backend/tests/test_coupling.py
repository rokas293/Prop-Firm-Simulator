"""FXR_V2_SPEC.md section 8 (G10c): the bot and the human on ONE account.

The gates:
  * the same manual events give the same bot trades, rejections, decisions, account
    observations, balance and verdict however the replay is stepped between them;
  * a manual loss locks the bot for the trading day, and it resumes the next one;
  * a manual float past the max loss ends the bot's run at the verdict's bar;
  * the bot's reservation is what the manual book may not use (server and API);
  * a manual event stamped behind the bars the engine has consumed is refused;
  * a run from before G10c is judged and rebuilt exactly as it was.
Bot-only parity with the offline engine is the existing suite (test_autopilot_parity.py).
"""
from __future__ import annotations

import random
from typing import Dict, List

import pandas as pd
import pytest

from app.backend.services import autopilot_service, bt_session_service as bts
from app.backend.tests.test_autopilot import (  # noqa: F401 -- fixtures + helpers
    _manual_trade, _position, get, save, trades, window_of,
)
from app.backend.tests.test_autopilot_parity import (  # noqa: F401
    SYMBOL, _unix, api, create_session, mnq, move_cursor, reopen, switch_on,
)

pytestmark = pytest.mark.needs_data

CAP_RULES = {
    "profit_target": 3000.0, "max_loss": 2000.0, "max_loss_type": "eod_trailing", "max_loss_locks_at_start": True,
    "daily_loss_limit": None, "consistency_pct": None, "max_contracts": 2, "no_overnight": False,
}


# ---------------------------------------------------------------------------------------------
# stepping independence
# ---------------------------------------------------------------------------------------------

def _between(rng, pattern: str, a: int, b: int) -> List[int]:
    """Indices strictly between waypoints a and b, the way `pattern` would step them."""
    if pattern == "minute":
        return list(range(a + 1, b))
    if pattern == "5min":
        return list(range(a + 5, b, 5))
    if pattern == "hour":
        return list(range(a + 60, b, 60))
    if pattern == "jump":
        return []
    out, i = [], a
    while True:
        i += rng.choice([1, 2, 7, 23, 90])
        if i >= b:
            return out
        out.append(i)


def play(api, mnq, window, events: List[dict], waypoints: List[int], pattern: str, seed: int = 3,
         act_after: bool = False) -> str:
    """One session, the manual events at fixed stamps. A user stops at every action, so each
    waypoint is a stop in every pattern; only the way between them differs. A position is saved
    with every cursor save from its entry on, and its exit is journaled before the first save at
    or after it (what the UI does: journal, then persist).

    `act_after`: a market action AT the cursor happens after the step's own save (step, persist,
    THEN click), so the engine has consumed that bar without the action; the action's save repeats
    the same cursor. Without it the action and the cursor go in one save (the batched-lag case:
    the engine first sees the bar together with the action)."""
    sid = create_session(api, window[0], window[-1])["id"]
    switch_on(api, sid)
    rng = random.Random(seed)
    stops = sorted({0, *waypoints, len(window) - 1})
    posted = set()
    actions = {ev["entry"] for ev in events if ev["entry"] in waypoints} | {ev["exit"] for ev in events if ev["exit"] in waypoints}

    def held_at(i, *, entering: bool, leaving: bool):
        out = []
        for ev in events:
            started = ev["entry"] < i or (ev["entry"] == i and entering)
            ended = ev["exit"] < i or (ev["exit"] == i and leaving)
            if started and not ended:
                out.append(ev["position"])
        return out

    def journal(i):
        for k, ev in enumerate(events):
            if k not in posted and ev["exit"] <= i:
                r = api.post(f"/api/bt-sessions/{sid}/trades", json=ev["trade"])
                assert r.status_code == 200, r.text
                posted.add(k)

    for a, b in zip(stops, stops[1:]):
        for i in [*_between(rng, pattern, a, b), b]:
            t = _unix(window[i])
            if act_after and i in actions:
                save(api, sid, t, held_at(i, entering=False, leaving=False))   # the step's own save
            journal(i)
            save(api, sid, t, held_at(i, entering=True, leaving=True))
    return sid


def outcome(api, sid: str) -> Dict[str, object]:
    s = get(api, sid)
    ap = s["autopilot"]
    stats = api.get(f"/api/runs/bt:{sid}/stats").json()["result"]
    recs = api.get(f"/api/bt-sessions/{sid}/decisions").json()["decisions"]
    return {
        "bot_trades": [
            (t["entry_time"], t["exit_time"], t["side"], t["size_contracts"], t["entry_price"], t["exit_price"],
             t["pnl_usd"], t["exit_type"])
            for t in trades(api, sid) if t["source"] == "bot"
        ],
        "manual_trades": [(t["entry_time"], t["exit_time"], t["pnl_usd"]) for t in trades(api, sid) if t["source"] == "manual"],
        "rejections": ap["rejections"],
        "decisions": [(r["id"], r["kind"], r["code"], (r["execution"] or {}).get("status"),
                       (r["execution"] or {}).get("reason")) for r in recs],
        "account_rows": autopilot_service.read_account_rows(sid),
        "equity_rows": autopilot_service.read_equity_rows(sid),
        "balance": s["account"]["balance"],
        "bot_balance": ap["bot_balance"],
        "status": ap["status"],
        "verdict": (stats["status"], stats["fail_reason"], stats["final_balance"], stats["resolved_time"]),
    }


def _events(mnq, window) -> List[dict]:
    px = lambda i: float(mnq.loc[window[i], "close"])
    # A: entered AT a stop (a market action), well above the market so it floats a loss, closed by hand
    a_entry, a_exit = 100, 150
    # B: entered and stopped out INSIDE a jump (a resting order that filled and hit its stop): no stop at either end
    b_entry, b_exit = 230, 262
    return [
        {
            "entry": a_entry, "exit": a_exit,
            "position": _position(window, a_entry, px(a_entry) + 120.0, "a"),
            "trade": _manual_trade(window, a_entry, a_exit, price=px(a_entry) + 120.0, pnl=-241.3, mae=120.0, tid="a"),
        },
        {
            "entry": b_entry, "exit": b_exit,
            "position": _position(window, b_entry, px(b_entry) + 40.0, "b"),
            "trade": {**_manual_trade(window, b_entry, b_exit, price=px(b_entry) + 40.0, pnl=-81.3, mae=40.0, tid="b"),
                      "exit_type": "stop_loss"},
        },
    ]


def test_manual_events_give_the_same_account_however_the_replay_is_stepped(api, mnq):
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 10)
    events = _events(mnq, window)
    waypoints = [100, 150]                     # the user stops where they act; B is inside a jump
    got = {p: outcome(api, play(api, mnq, window, events, waypoints, p)) for p in ("minute", "5min", "hour", "random", "jump")}
    # ... and when the click comes AFTER the step's own save, so the engine has already consumed
    # the action's bar without it (the case that makes "manual first" impossible)
    for p in ("minute", "random", "jump"):
        got[p + "+act-after"] = outcome(api, play(api, mnq, window, events, waypoints, p, act_after=True))

    ref = got["minute"]
    assert len(ref["manual_trades"]) == 2 and len(ref["bot_trades"]) >= 1
    # the manual book was in the account: its realized P&L is in the balance and in the observations
    assert ref["balance"] == pytest.approx(ref["bot_balance"] - 241.3 - 81.3)
    assert any(r[4] for r in ref["account_rows"])
    for pattern, o in got.items():
        for key in ref:
            assert o[key] == ref[key], f"{pattern}: {key} differs"


def test_a_restart_rebuilds_the_coupled_run_exactly(api, mnq):
    """The engine is rebuilt from the stored run plus the manual journal as it is NOW; a view of bar t
    uses only what is stamped before t, so it must reproduce what the live run saw (the rebuild is
    checked against the journaled bot trades and balance, and the account log is rewritten)."""
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 10)
    sid = play(api, mnq, window, _events(mnq, window), [100, 150], "random")
    before = outcome(api, sid)
    assert before["status"] in ("running", "failed", "passed") and before["account_rows"]

    autopilot_service.forget(sid)
    data = bts._read(sid)
    live = autopilot_service._live_for(sid, data)
    assert live is not None and data["autopilot"]["status"] != "error", data["autopilot"].get("status_detail")
    after = outcome(api, sid)
    for key in ("bot_trades", "account_rows", "equity_rows", "balance", "verdict", "decisions"):
        assert after[key] == before[key], key


def _as_before_r1(sid: str) -> None:
    """These G10c tests hold a position THROUGH a daily lock, which a convention-2 session (every new
    one) refuses: its sim broker flattens at the lock and the server cross-checks it (R1,
    test_daily_lock_flat.py). What they pin -- the coupled bot lock, and which saves a lock refuses --
    is the same on a session saved before R1, so they run on one (no `engine_convention`)."""
    import json as _json

    from app.backend.services import bt_session_service as _bts

    path = _bts._session_dir(sid) / "session.json"
    raw = _json.loads(path.read_text(encoding="utf-8"))
    raw.pop("engine_convention", None)
    path.write_text(_json.dumps(raw), encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# a manual loss gates the bot
# ---------------------------------------------------------------------------------------------

def test_a_manual_loss_locks_the_bot_for_the_trading_day_and_it_resumes_the_next(api, mnq):
    start = reopen("2023-03-07")                    # Monday 18:00 ET: trading day 2023-03-07 starts
    window = window_of(mnq, start, 30)
    sid = create_session(api, start, window[-1])["id"]
    _as_before_r1(sid)
    switch_on(api, sid)

    i0, i1 = 10, 40
    entry = float(mnq.loc[window[i0], "close"])
    # 1 MNQ about 520 points above the market: a ~$1,040 float loss from the next bar, past the
    # $1,000 daily limit (and well inside the $2,000 max loss), while the bot is flat
    save(api, sid, _unix(window[i0]))
    pos = _position(window, i0, entry + 520.0, "lock")
    after = save(api, sid, _unix(window[i0 + 1]), [pos])
    assert after["autopilot"]["daily_locked"] is True                # the account's lock, not the bot's own
    assert after["autopilot"]["status"] == "running"                 # a lock is not a fail

    # carried through the day (the Asia open is in here: nothing may be decided on it)
    save(api, sid, _unix(window[i1]), [pos])
    ev = {**_manual_trade(window, i0, i1, price=entry + 520.0, pnl=-1041.3, mae=520.0, tid="lock")}
    assert api.post(f"/api/bt-sessions/{sid}/trades", json=ev).status_code == 200
    save(api, sid, _unix(window[i1]), [])

    # the rest of the replay in 15 minute steps
    for i in range(i1 + 15, len(window), 15):
        move_cursor(api, sid, _unix(window[i]))
    move_cursor(api, sid, _unix(window[-1]))

    day_end = pd.Timestamp("2023-03-07 17:00", tz="America/New_York").tz_convert("UTC")
    bot = [t for t in trades(api, sid) if t["source"] == "bot"]
    locked_from = window[i0 + 1]
    # no bot trade OPENED inside the locked stretch (a decision on the lock bar itself would fill after)
    assert [t for t in bot if locked_from <= pd.Timestamp(t["entry_time"], unit="s", tz="UTC") < day_end] == []
    # and no decision was taken in it
    recs = api.get(f"/api/bt-sessions/{sid}/decisions").json()["decisions"]
    assert [r for r in recs if locked_from < pd.Timestamp(r["time"], unit="s", tz="UTC") < day_end] == []
    # the next trading day it trades again
    assert any(pd.Timestamp(t["entry_time"], unit="s", tz="UTC") >= day_end for t in bot)
    assert get(api, sid)["autopilot"]["daily_locked"] is False


def test_a_manual_float_past_the_max_loss_ends_the_bots_run_at_the_verdicts_bar(api, mnq):
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 12)
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    i0 = 200
    save(api, sid, _unix(window[i0]))
    big = _position(window, i0, float(mnq.loc[window[i0], "close"]) + 1100.0, "big")
    save(api, sid, _unix(window[i0 + 3]), [big])
    s = get(api, sid)
    stats = api.get(f"/api/runs/bt:{sid}/stats").json()["result"]
    assert s["autopilot"]["status"] == "failed"
    assert (stats["status"], stats["fail_reason"]) == ("failed", "mll_breach")
    assert stats["resolved_time"] == _unix(window[i0 + 1])
    assert autopilot_service.read_equity_rows(sid)[-1][0] == stats["resolved_time"]
    # a failed run cannot be switched on again, and nothing is left reserved
    assert s["autopilot"]["reserved_contracts"] == 0
    assert api.post(f"/api/bt-sessions/{sid}/autopilot", json={"enabled": True, "config_id": "strategy_session_open"}).status_code == 400


# ---------------------------------------------------------------------------------------------
# the reservation
# ---------------------------------------------------------------------------------------------

def test_the_manual_book_may_not_use_what_the_bot_reserves(api, mnq):
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 4)
    sid = create_session(api, start, window[-1])["id"]            # Topstep: 50 micros (5.0); both legs size 1
    s = switch_on(api, sid)
    assert s["autopilot"]["coupling"] == 2 and s["autopilot"]["reserved_contracts"] == 1

    px = float(mnq.loc[window[5], "close"])
    t = _unix(window[5])
    ok = api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": [_position(window, 5, px, "m", 49)]})
    assert ok.status_code == 200, ok.text                          # 50 - 1 reserved = 49 micros
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": [_position(window, 5, px, "m", 50)]})
    assert r.status_code == 400
    assert "Autopilot reserves 1 micro of the 50 micros" in r.json()["detail"]
    # a working order is held to the same room
    wo = {"id": "w", "instrument": SYMBOL, "side": "long", "order_type": "limit", "price": px - 50.0, "contracts": 50,
          "placed_time": t}
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": [], "working_orders": [wo]})
    assert r.status_code == 400

    # switching it off releases the room
    off = api.post(f"/api/bt-sessions/{sid}/autopilot", json={"enabled": False})
    assert off.status_code == 200 and off.json()["autopilot"]["reserved_contracts"] == 0
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": [_position(window, 5, px, "m", 50)]})
    assert r.status_code == 200, r.text


def test_a_manual_position_held_when_the_bot_goes_on_is_grandfathered_and_the_bot_yields(api, mnq):
    """2-contract cap, the human already holds 2, then the bot is switched on: the save that keeps
    the position is accepted, and the bot's own entry is refused for the cap (never the human's)."""
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 6)
    r = api.post("/api/bt-sessions", json={
        "instrument": SYMBOL, "base_timeframe": "1min", "start_time": _unix(start), "end_date": _unix(window[-1]),
        "starting_balance": 50000.0, "risk_per_trade_percent": 1.0, "quick_quantity": 1,
        "commission_per_contract": 1.3, "prop_ruleset": "custom", "prop_rules": CAP_RULES,
    })
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    i0 = 5
    px = float(mnq.loc[window[i0], "close"])
    held = [_position(window, i0, px, "held", 2)]
    save(api, sid, _unix(window[i0]), held)                        # the human holds the whole cap
    switch_on(api, sid)
    s = save(api, sid, _unix(window[i0 + 10]), held)                # grandfathered: still accepted
    assert s["autopilot"]["reserved_contracts"] == 1
    # step through the Asia open (20:03 ET entry in this window) with the position carried
    for i in range(i0 + 20, len(window), 20):
        s = save(api, sid, _unix(window[i]), held)
    ap = s["autopilot"]
    assert ap["rejections"] >= 1 and ap["trades"] == 0             # the bot was refused, never filled
    recs = api.get(f"/api/bt-sessions/{sid}/decisions").json()["decisions"]
    assert any((r["execution"] or {}).get("reason") == "position_limit" for r in recs)


# ---------------------------------------------------------------------------------------------
# late events and legacy runs
# ---------------------------------------------------------------------------------------------

def test_a_manual_event_behind_the_bars_the_bot_has_consumed_is_refused(api, mnq):
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 6)
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    move_cursor(api, sid, _unix(window[200]))
    px = float(mnq.loc[window[50], "close"])
    late = _manual_trade(window, 50, 80, price=px, tid="late")
    r = api.post(f"/api/bt-sessions/{sid}/trades", json=late)
    assert r.status_code == 400 and "already traded" in r.json()["detail"]
    # a position first appearing behind the engine is refused the same way
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[200]), "positions": [_position(window, 50, px, "late2")]})
    assert r.status_code == 400 and "already traded" in r.json()["detail"]
    # at the cursor itself it is fine
    ok = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[200]), "positions": [_position(window, 200, px, "now")]})
    assert ok.status_code == 200, ok.text


def test_a_run_from_before_coupling_keeps_its_own_book_gating_and_its_verdict_walk(api, mnq):
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 12)
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    # what a G10a/G10b session.json looks like: no coupling marker, and no account file
    data = bts._read(sid)
    data["autopilot"].pop("coupling", None)
    data["autopilot"].pop("reserved_contracts", None)
    bts._write(sid, data)
    autopilot_service._account_path(sid).unlink(missing_ok=True)
    autopilot_service.forget(sid)

    i0 = 200
    save(api, sid, _unix(window[i0]))
    big = _position(window, i0, float(mnq.loc[window[i0], "close"]) + 1100.0, "big")
    s = save(api, sid, _unix(window[i0 + 20]), [big])
    assert s["autopilot"]["coupling"] == 1 and s["autopilot"]["reserved_contracts"] == 0
    assert s["autopilot"]["status"] == "running"                  # its own book only, as G10a documented
    assert not autopilot_service._account_path(sid).exists()
    # the manual breach is still the verdict's (the per-bar walk), as it was
    stats = api.get(f"/api/runs/bt:{sid}/stats").json()["result"]
    assert stats["status"] == "failed" and stats["fail_reason"] == "mll_breach" or stats["status"] == "incomplete"
    # and a restart rebuilds it exactly (no error status)
    autopilot_service.forget(sid)
    move_cursor(api, sid, _unix(window[i0 + 40]))
    assert get(api, sid)["autopilot"]["status"] in ("running", "failed", "passed")


# ---------------------------------------------------------------------------------------------
# the daily loss lock blocks MANUAL entries (G10c follow-up)
# ---------------------------------------------------------------------------------------------

def test_a_reached_daily_loss_limit_refuses_new_manual_entries_until_the_next_trading_day(api, mnq):
    start = reopen("2023-03-07")                       # Monday 18:00 ET
    window = window_of(mnq, start, 30)
    sid = create_session(api, start, window[-1])["id"]  # Topstep numbers: $1,000 daily limit, no bot
    i0, i1 = 10, 100
    save(api, sid, _unix(window[i0]))
    px = float(mnq.loc[window[i0], "close"])
    save(api, sid, _unix(window[i1]), [_position(window, i0, px, "loser")])
    loss = _manual_trade(window, i0, i1, price=px, pnl=-1050.0, mae=525.0, tid="loser")
    assert api.post(f"/api/bt-sessions/{sid}/trades", json=loss).status_code == 200
    save(api, sid, _unix(window[i1]), [])               # flat: the exit was allowed

    # locked: a new market position and a new working order are both refused, with the reason
    t = _unix(window[i1])
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": [_position(window, i1, px, "again")]})
    assert r.status_code == 400 and "daily loss limit reached" in r.json()["detail"]
    wo = {"id": "w1", "instrument": SYMBOL, "side": "long", "order_type": "limit", "price": px - 20.0, "contracts": 1,
          "placed_time": t}
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": t, "positions": [], "working_orders": [wo]})
    assert r.status_code == 400 and "daily loss limit reached" in r.json()["detail"]
    # a save with nothing new in it is untouched (stepping on while flat)
    assert api.patch(f"/api/bt-sessions/{sid}/cursor", json={"cursor_time": _unix(window[i1 + 5]), "positions": []}).status_code == 200

    # the next trading day (Tuesday 18:00 ET onward) the lock is over
    nxt = pd.Timestamp("2023-03-07 18:05", tz="America/New_York").tz_convert("UTC")
    ok = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(nxt), "positions": [_position(window, window.get_loc(nxt), px, "tomorrow")]})
    assert ok.status_code == 200, ok.text


def test_the_daily_lock_never_refuses_an_exit_or_a_resting_order_placed_before_it(api, mnq):
    start = reopen("2023-03-07")
    window = window_of(mnq, start, 8)
    sid = create_session(api, start, window[-1])["id"]
    _as_before_r1(sid)
    px = float(mnq.loc[window[10], "close"])
    wo = {"id": "early", "instrument": SYMBOL, "side": "long", "order_type": "limit", "price": px - 30.0, "contracts": 1,
          "placed_time": _unix(window[10])}
    assert api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[10]), "positions": [], "working_orders": [wo]}).status_code == 200
    # a loss elsewhere in the account locks the day (1 MNQ held 520 points under water, then closed)
    held = _position(window, 11, px + 520.0, "big")
    for i in (11, 60):       # the working order rides along, as the browser's saves carry it
        r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
            "cursor_time": _unix(window[i]), "positions": [held], "working_orders": [wo]})
        assert r.status_code == 200, r.text
    assert api.post(f"/api/bt-sessions/{sid}/trades",
                    json=_manual_trade(window, 11, 60, price=px + 520.0, pnl=-1050.0, mae=525.0, tid="big")).status_code == 200
    # the resting order placed before the lock fills during it: that save is not a new decision
    filled = _position(window, 61, px - 30.0, "early")
    r = api.patch(f"/api/bt-sessions/{sid}/cursor", json={
        "cursor_time": _unix(window[61]), "positions": [filled], "working_orders": []})
    assert r.status_code == 200, r.text
