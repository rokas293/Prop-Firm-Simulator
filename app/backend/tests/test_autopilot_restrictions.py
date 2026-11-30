"""FXR_V2_SPEC.md section 8 (G10c): Autopilot on a session whose rules include no-overnight /
no-weekend / no-news. The engine holds the bot to them (propbt/engine/restrictions.py); the
gate is the same exact equality as the parity suite, against the offline engine given the
same rules: trades, rejections, balance, the per-bar equity timeline and the verdict.
"""
from __future__ import annotations

import dataclasses

import pandas as pd
import pytest

from app.backend import models
from app.backend.services import news_service, prop_presets
from app.backend.tests.test_autopilot_parity import (  # noqa: F401 -- fixtures + helpers
    SYMBOL, _unix, api, compare_account, compare_equity, compare_trades, cursor_plan, drive, mnq, move_cursor,
    offline_run, reopen, switch_on,
)
from propbt.config import load_prop_rules
from propbt.engine.events import FillType

pytestmark = pytest.mark.needs_data


def rules_dict(**over) -> dict:
    return {**prop_presets.topstep_50k().rules.model_dump(), **over}    # R1: the preset (flat by 16:10) = load_prop_rules()


def make_session(api, start, end, rules: dict) -> str:
    r = api.post("/api/bt-sessions", json={
        "instrument": SYMBOL, "base_timeframe": "1min", "start_time": _unix(start), "end_date": _unix(end),
        "starting_balance": 50000.0, "risk_per_trade_percent": 1.0, "quick_quantity": 1,
        "commission_per_contract": 1.3, "prop_ruleset": "custom", "prop_rules": rules,
    })
    assert r.status_code == 200, r.text
    return r.json()["id"]


def unrestricted_cfg():
    """The engine rules with the holding rule off. `load_prop_rules()` flattens at 16:10 since R1, so a
    bare `offline_run` is no longer unrestricted: the trades at 16:24 / 16:41 ET these tests build
    their close time from would be refused and every test here would skip, proving nothing."""
    return dataclasses.replace(load_prop_rules(), no_overnight=False, close_time=None)


def engine_cfg(rules: dict):
    return prop_presets.engine_config(models.PropRules(**rules), 50000.0, {SYMBOL: 1.3})


def et_hhmm(ts: pd.Timestamp) -> str:
    return ts.tz_convert("America/New_York").strftime("%H:%M")


def run_session(api, mnq, start, end, rules: dict, pattern: str, news_events=None):
    window = mnq.loc[start:end].index
    sid = make_session(api, start, window[-1], rules)
    switch_on(api, sid)
    drive(api, sid, window, pattern)
    ref = offline_run(mnq, window[0], window[-1], prop_cfg=engine_cfg(rules), news_events=news_events)
    compare_trades(api, sid, ref)
    compare_account(api, sid, ref)
    compare_equity(sid, ref)
    return sid, ref


def a_close_inside_a_trade(mnq, start, end) -> str:
    """An ET HH:MM that lands two minutes into the first trade the unrestricted run takes
    between 09:35 and 16:50 ET, so a flatten at that close is certain to happen."""
    base = offline_run(mnq, mnq.loc[start:end].index[0], mnq.loc[start:end].index[-1], prop_cfg=unrestricted_cfg())
    for t, _ in base.trades:
        hh = t.entry_ts.tz_convert("America/New_York")
        if (9, 35) <= (hh.hour, hh.minute) < (16, 50) and (t.exit_ts - t.entry_ts) >= pd.Timedelta(minutes=5):
            return et_hhmm(t.entry_ts + pd.Timedelta(minutes=2))
    pytest.skip("no suitable trade in the window")


# ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("pattern", ["hour", "random", "jump"])
def test_no_overnight_flattens_and_refuses_exactly_like_the_offline_engine(api, mnq, pattern):
    start, end = reopen("2023-03-07"), reopen("2023-03-10")
    close = a_close_inside_a_trade(mnq, start, end)
    rules = rules_dict(no_overnight=True, close_time=close)
    sid, ref = run_session(api, mnq, start, end, rules, pattern)

    kinds = [f.fill_type for f in ref.result.fills]
    assert FillType.SESSION_CLOSE_FLATTEN in kinds          # the close really bit
    got = api.get(f"/api/bt-sessions/{sid}/trades").json()
    assert "session_close" in {t["exit_type"] for t in got}
    s = api.get(f"/api/bt-sessions/{sid}").json()
    assert s["autopilot"]["status"] in ("running", "failed", "passed")
    assert {r.reason for r in ref.result.rejections} <= {"position_already_open", "after_close", "position_limit"}


def test_the_rules_actually_change_what_the_bot_does(api, mnq):
    """A harness that cannot tell a restricted run from an unrestricted one proves nothing."""
    start, end = reopen("2023-03-07"), reopen("2023-03-10")
    close = a_close_inside_a_trade(mnq, start, end)
    window = mnq.loc[start:end].index
    plain = offline_run(mnq, window[0], window[-1], prop_cfg=unrestricted_cfg())
    held = offline_run(mnq, window[0], window[-1], prop_cfg=engine_cfg(rules_dict(no_overnight=True, close_time=close)))
    assert [(_unix(t.entry_ts), _unix(t.exit_ts)) for t, _ in plain.trades] != \
           [(_unix(t.entry_ts), _unix(t.exit_ts)) for t, _ in held.trades]


def test_the_faithful_topstep_preset_runs_and_matches_offline(api, mnq):
    """A NEW session on the preset: flat by 16:10 ET (prop_rules.yaml holding.flat_by_et)."""
    start, end = reopen("2023-03-07"), reopen("2023-03-09")
    window = mnq.loc[start:end].index
    r = api.post("/api/bt-sessions", json={
        "instrument": SYMBOL, "base_timeframe": "1min", "start_time": _unix(start), "end_date": _unix(window[-1]),
        "starting_balance": 50000.0, "risk_per_trade_percent": 1.0, "quick_quantity": 1,
        "commission_per_contract": 1.3, "prop_ruleset": "topstep_50k",
    })
    assert r.status_code == 200, r.text
    sid, acct = r.json()["id"], r.json()["account"]
    assert acct["prop_ruleset"] == "topstep_50k"
    assert acct["prop_rules"]["no_overnight"] is True and acct["prop_rules"]["close_time"] == "16:10"
    switch_on(api, sid)
    drive(api, sid, window, "hour")
    ref = offline_run(mnq, window[0], window[-1], prop_cfg=engine_cfg(acct["prop_rules"]))
    compare_trades(api, sid, ref)
    compare_account(api, sid, ref)
    compare_equity(sid, ref)


def test_no_news_refuses_the_entry_inside_the_window_exactly_like_the_offline_engine(api, mnq, tmp_path, monkeypatch):
    start, end = reopen("2023-03-07"), reopen("2023-03-09")
    window = mnq.loc[start:end].index
    base = offline_run(mnq, window[0], window[-1])
    entries = [f for f in base.result.fills if f.fill_type is FillType.ENTRY]
    assert len(entries) >= 3
    # an event on the third entry's fill bar: the bar the order would have filled on
    event = entries[2].ts
    csv = tmp_path / "news.csv"
    csv.write_text(f"timestamp_utc,event,impact\n{event.isoformat()},Test event,high\n", encoding="utf-8")
    monkeypatch.setenv("PROPBT_NEWS_EVENTS_PATH", str(csv))
    events = [pd.Timestamp(e.time, unit="s", tz="UTC") for e in news_service.all_events()]
    assert events == [event]

    rules = rules_dict(no_news=True, news_window_minutes=5)
    sid, ref = run_session(api, mnq, start, end, rules, "random", news_events=events)
    assert any(r.reason == "news_window" for r in ref.result.rejections)
    assert len([f for f in ref.result.fills if f.fill_type is FillType.ENTRY]) < len(entries) + 1
    ap = api.get(f"/api/bt-sessions/{sid}").json()["autopilot"]
    assert ap["rejections"] == len(ref.result.rejections)
    # the refused entry is a decision record with its reason, not a silent gap
    recs = api.get(f"/api/bt-sessions/{sid}/decisions").json()["decisions"]
    assert any((r.get("execution") or {}).get("reason") == "news_window" for r in recs)
