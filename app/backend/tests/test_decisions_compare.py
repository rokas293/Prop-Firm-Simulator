"""FXR_V2_SPEC.md section 8 (G10b): decision records through the session API, and run compare.

Records: what the Autopilot run served is exactly what the offline engine records for the
same window; nothing is served for a bar the cursor has not reached; they survive a
restart; every filled entry links to its journaled trade.

Compare: each compared run equals an independent offline run of that config (the same
trades, P&L, stats and verdict, `==`), the window never runs past the cursor, and a run
opened as a replay session reproduces the compared run's trades and records.
"""
from __future__ import annotations

import copy
import json
from typing import List

import pandas as pd
import pytest
import yaml

from app.backend.services import autopilot_service, compare_service
from app.backend.tests.test_autopilot_parity import (  # noqa: F401 -- fixtures + helpers
    CONFIG_ID, SYMBOL, SESS, api, create_session, cursor_plan, drive, mnq, move_cursor, offline_run, reopen,
    switch_on, _unix,
)
from propbt.config import CONFIG_DIR, load_contracts, load_execution, load_prop_rules
from propbt.engine.backtester import run_backtest
from propbt.engine.decisions import DecisionLog
from propbt.sim.combine import DEFAULT_WARMUP_DAYS
from propbt.strategy.combined import build_combined_strategy_factory
from propbt.strategy.session_open import parse_session_open_config


def offline_records(mnq: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, config_text: str) -> DecisionLog:
    """The decision records the offline engine writes for a window (the reference)."""
    run_cfg = parse_session_open_config(yaml.safe_load(config_text))
    warm = max(mnq.index[0], start - pd.Timedelta(days=DEFAULT_WARMUP_DAYS))
    log = DecisionLog()
    strat = build_combined_strategy_factory(run_cfg, SESS, None, recorder=log)()
    run_backtest(
        mnq.loc[warm:end], symbol=SYMBOL, strategy=strat, contracts=load_contracts(),
        prop_rules_config=load_prop_rules(), sessions_config=SESS,
        slippage_ticks=load_execution().slippage_ticks, trading_start_ts=start, decisions=log,
    )
    return log


def base_text() -> str:
    return (CONFIG_DIR / f"{CONFIG_ID}.yaml").read_text(encoding="utf-8")


def served(api, sid: str) -> List[dict]:
    r = api.get(f"/api/bt-sessions/{sid}/decisions")
    assert r.status_code == 200, r.text
    return r.json()["decisions"]


def _same_record(got: dict, want: dict) -> None:
    for k in ("id", "kind", "leg", "session", "trading_day", "time", "code", "label", "short", "inputs",
              "levels", "order", "trade_key"):
        assert got[k] == want[k], f"{want['id']} {k}: {got[k]!r} != {want[k]!r}"
    assert (got["execution"] or None) == (None if want["execution"] is None else {
        **{k: None for k in ("time", "price", "sl_price", "tp_price", "contracts", "reason")}, **want["execution"]})
    if want["exit"] is not None:
        assert got["exit"] == {k: want["exit"].get(k) for k in
                               ("entry_id", "exit_type", "entry_price", "exit_price", "points", "pnl_usd")}


# ---- decisions through the session ---------------------------------------------------------------

@pytest.fixture()
def run10h(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + pd.Timedelta(hours=10)].index
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    drive(api, sid, window, "5min")
    return sid, window, start


def test_the_served_records_are_exactly_the_offline_engines(api, mnq, run10h):
    sid, window, start = run10h
    want = offline_records(mnq, window[0], window[-1], base_text())
    got = served(api, sid)
    assert len(want.records) >= 10 and {r["kind"] for r in want.records} == {"entry", "skip", "exit"}
    assert [g["id"] for g in got] == [w["id"] for w in want.records]
    for g, w in zip(got, want.records):
        _same_record(g, w)
    ap = api.get(f"/api/bt-sessions/{sid}").json()["autopilot"]
    assert ap["decisions"] == want.counts()


def test_nothing_is_served_for_a_bar_the_cursor_has_not_reached(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + pd.Timedelta(hours=10)].index
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    want = offline_records(mnq, window[0], window[-1], base_text())
    decided = [r for r in want.records if r["kind"] == "entry"]
    assert len(decided) >= 2
    target = decided[1]
    t = target["time"]
    before = [pd.Timestamp(t, unit="s", tz="UTC") - pd.Timedelta(minutes=1)]
    drive(api, sid, window[window <= before[0]], "5min")
    got = served(api, sid)
    assert all(g["time"] <= _unix(before[0]) for g in got)
    assert target["id"] not in {g["id"] for g in got}

    move_cursor(api, sid, t)                                 # the cursor reaches the decision bar
    at = {g["id"]: g for g in served(api, sid)}
    assert target["id"] in at and at[target["id"]]["execution"] == {"status": "pending", **{
        k: None for k in ("time", "price", "sl_price", "tp_price", "contracts", "reason")}}

    move_cursor(api, sid, t + 60)                            # one bar later it fills (next open)
    after = {g["id"]: g for g in served(api, sid)}
    assert after[target["id"]]["execution"]["status"] == "filled"
    assert after[target["id"]]["execution"]["time"] == t + 60


def test_a_closed_trade_is_linked_from_its_entry_and_its_exit(api, run10h):
    sid, _, _ = run10h
    trades = {t["trade_key"]: t for t in api.get(f"/api/bt-sessions/{sid}/trades").json()}
    recs = served(api, sid)
    linked = [r for r in recs if r["kind"] in ("entry", "exit") and r["trade_id"] is not None]
    assert linked
    for r in linked:
        assert trades[r["trade_key"]]["trade_id"] == r["trade_id"]
    assert {r["kind"] for r in linked} == {"entry", "exit"}
    # every journaled bot trade is reachable from a decision
    assert {r["trade_key"] for r in linked} == set(trades)


def test_records_survive_a_restart_of_the_server(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + pd.Timedelta(hours=10)].index
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    half = window[: len(window) // 2]
    drive(api, sid, half, "5min")
    before = served(api, sid)
    assert any(r["execution"] and r["execution"]["status"] == "filled" for r in before)

    autopilot_service.forget(sid)                            # a restart: the engine is rebuilt from the stored run
    key = autopilot_service._key(sid)
    drive(api, sid, window[len(half) - 1:], "5min")          # the next save rebuilds, then carries on
    assert key in autopilot_service._LIVE
    want = offline_records(mnq, window[0], window[-1], base_text())
    got = served(api, sid)
    assert [g["id"] for g in got] == [w["id"] for w in want.records]
    for g, w in zip(got, want.records):
        _same_record(g, w)
    assert [g["id"] for g in got][: len(before)] == [b["id"] for b in before]


def test_a_session_without_a_run_serves_no_records(api, mnq):
    start = reopen("2023-03-07")
    sid = create_session(api, start, start + pd.Timedelta(hours=1))["id"]
    assert served(api, sid) == []
    assert api.get("/api/bt-sessions/nope/decisions").status_code == 404


def test_switching_off_cancels_the_pending_decision_in_its_record(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + pd.Timedelta(hours=4)].index
    want = offline_records(mnq, window[0], window[-1], base_text())
    first = next(r for r in want.records if r["kind"] == "entry")
    sid = create_session(api, start, window[-1])["id"]
    switch_on(api, sid)
    move_cursor(api, sid, first["time"])                     # decided, not yet filled
    r = api.post(f"/api/bt-sessions/{sid}/autopilot", json={"enabled": False})
    assert r.status_code == 200
    rec = next(g for g in served(api, sid) if g["id"] == first["id"])
    assert rec["execution"]["status"] == "cancelled"


# ---- compare --------------------------------------------------------------------------------------

VARIANTS = [
    {"label": "Baseline", "config_id": CONFIG_ID, "overrides": {}},
    {"label": "SL 8 / RR 2", "config_id": CONFIG_ID, "overrides": {
        "continuation.sl_points": 8.0, "continuation.rr": 2.0, "mean_reversion.rr": 2.0}},
    {"label": "Continuation only", "config_id": CONFIG_ID, "overrides": {"mean_reversion.enabled": False}},
]


def variant_text(v: dict) -> str:
    raw = yaml.safe_load(base_text())
    for key, value in v["overrides"].items():
        path = compare_service.OVERRIDES[key]
        node = raw
        for part in path[:-1]:
            node = node[part]
        node[path[-1]] = value
    return yaml.safe_dump(raw, sort_keys=False)


@pytest.fixture()
def compare_session(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + pd.Timedelta(hours=28)].index
    sid = create_session(api, start, window[-1])["id"]
    move_cursor(api, sid, _unix(window[-1]))
    return sid, window


def post_compare(api, sid: str, variants=VARIANTS, **extra):
    return api.post(f"/api/bt-sessions/{sid}/compare", json={"variants": variants, **extra})


def test_each_compared_run_equals_an_independent_offline_run(api, mnq, compare_session):
    sid, window = compare_session
    r = post_compare(api, sid)
    assert r.status_code == 200, r.text
    res = r.json()
    assert [run["key"] for run in res["runs"]] == ["a", "b", "c"]
    assert res["window"]["start"] == _unix(window[0]) and res["window"]["end"] == _unix(window[-1])

    for run, v in zip(res["runs"], VARIANTS):
        text = variant_text(v)
        path = CONFIG_DIR / f"__cmp_{run['key']}.yaml"
        path.write_text(text, encoding="utf-8")
        try:
            ref = offline_run(mnq, window[0], window[-1], config_path=str(path))
        finally:
            path.unlink(missing_ok=True)
        trades = [t for t, _ in ref.trades]
        assert len(run["trades"]) == len(trades)
        for got, want in zip(run["trades"], trades):
            assert (got["entry_time"], got["exit_time"], got["side"], got["entry_price"], got["exit_price"],
                    got["exit_type"], got["pnl_usd"], got["leg"]) == (
                _unix(want.entry_ts), _unix(want.exit_ts), want.side.value, want.entry_price, want.exit_price,
                want.exit_type.value, want.realized_pnl, want.leg)
        pnl = [t.realized_pnl for t in trades]
        s = run["stats"]
        assert s["trades"] == len(trades) and s["wins"] == sum(1 for p in pnl if p > 0)
        assert s["net_pnl_usd"] == sum(pnl)
        assert s["final_balance"] == ref.result.combine.final_balance
        assert s["rejections"] == len(ref.result.rejections)
        if trades:
            assert s["expectancy_usd"] == sum(pnl) / len(pnl)
            assert s["win_rate"] == s["wins"] / len(trades)
        status = ref.result.combine.status
        assert run["verdict"] == {"incomplete": "in_progress"}.get(status, status)
        peak, dd = 50000.0, 0.0
        for row in ref.result.equity_log:
            peak = max(peak, row.equity)
            dd = max(dd, peak - row.equity)
        assert s["max_drawdown_usd"] == dd
        assert run["equity"][0] == [float(_unix(window[0])), 50000.0]
        assert run["equity"][-1][0] == float(_unix(ref.result.equity_log[-1].ts))
        assert run["equity"][-1][1] == ref.result.equity_log[-1].equity
    # the three configs really differ, or the comparison proves nothing
    assert len({json.dumps(run["trades"]) for run in res["runs"]}) == 3
    assert res["runs"][2]["stats"]["trades"] < res["runs"][0]["stats"]["trades"]


def test_a_compared_runs_decisions_are_the_offline_engines_and_persisted(api, mnq, compare_session):
    sid, window = compare_session
    res = post_compare(api, sid).json()
    for run, v in zip(res["runs"], VARIANTS):
        want = offline_records(mnq, window[0], window[-1], variant_text(v))
        r = api.get(f"/api/bt-sessions/{sid}/compare/{res['id']}/runs/{run['key']}/decisions")
        assert r.status_code == 200
        got = r.json()
        assert [g["id"] for g in got] == [w["id"] for w in want.records]
        for g, w in zip(got, want.records):
            _same_record(g, w)
        assert run["stats"]["decisions"] == want.counts()
    # stored: listing and fetching return the same result
    assert api.get(f"/api/bt-sessions/{sid}/compare/{res['id']}").json() == res
    assert api.get(f"/api/bt-sessions/{sid}/compare").json()[0] == res


def test_the_window_never_runs_past_the_cursor(api, mnq):
    start = reopen("2023-03-07")
    window = mnq.loc[start:start + pd.Timedelta(hours=28)].index
    sid = create_session(api, start, window[-1])["id"]
    mid = window[len(window) // 2]
    move_cursor(api, sid, _unix(mid))
    res = post_compare(api, sid).json()
    assert res["window"]["end"] == _unix(mid)
    # every trade, equity point and decision stops at the cursor
    for run in res["runs"]:
        assert all(t["exit_time"] <= _unix(mid) for t in run["trades"])
        assert run["equity"][-1][0] <= _unix(mid)
    late = post_compare(api, sid, to_time=_unix(window[-1]))
    assert late.status_code == 400 and "cursor" in late.json()["detail"]


def test_compare_refuses_what_it_cannot_run(api, mnq, compare_session):
    sid, _ = compare_session
    assert post_compare(api, sid, VARIANTS[:1]).status_code == 400
    assert post_compare(api, sid, VARIANTS + [VARIANTS[0]] * 2).status_code == 400
    bad = [VARIANTS[0], {"config_id": CONFIG_ID, "overrides": {"continuation.sl_pts": 5}}]
    r = post_compare(api, sid, bad)
    assert r.status_code == 400 and "unknown setting" in r.json()["detail"]
    news = [VARIANTS[0], {"config_id": "strategy", "overrides": {}}]
    r = post_compare(api, sid, news)
    assert r.status_code == 400 and "news" in r.json()["detail"]
    nothing = [VARIANTS[0], {"config_id": CONFIG_ID, "overrides": {
        "continuation.enabled": False, "mean_reversion.enabled": False}}]
    assert post_compare(api, sid, nothing).status_code == 400
    wrong_rr = [VARIANTS[0], {"config_id": CONFIG_ID, "overrides": {"continuation.rr": 1.25}}]
    assert post_compare(api, sid, wrong_rr).status_code == 400
    # a session that has not moved has nothing to compare
    start = reopen("2023-03-08")
    fresh = create_session(api, start, start + pd.Timedelta(hours=2))["id"]
    r = post_compare(api, fresh)
    assert r.status_code == 400 and "nothing to compare" in r.json()["detail"]


def test_a_compared_run_opens_as_a_replay_that_reproduces_it(api, mnq, compare_session):
    sid, window = compare_session
    res = post_compare(api, sid).json()
    run = res["runs"][1]
    r = api.post(f"/api/bt-sessions/{sid}/compare/{res['id']}/runs/{run['key']}/replay")
    assert r.status_code == 200, r.text
    new = r.json()
    nid = new["id"]
    assert nid != sid and new["start_time"] == res["window"]["start"] and new["end_date"] == res["window"]["end"]
    assert new["cursor_time"] == res["window"]["start"]                      # nothing of the window is shown yet
    ap = new["autopilot"]
    assert ap["enabled"] and ap["config_label"] == run["label"] and ap["trading_start"] == res["window"]["start"]
    assert new["account"]["prop_ruleset"] == api.get(f"/api/bt-sessions/{sid}").json()["account"]["prop_ruleset"]
    assert new["account"]["starting_balance"] == 50000.0

    # asking again opens the same session
    again = api.post(f"/api/bt-sessions/{sid}/compare/{res['id']}/runs/{run['key']}/replay").json()
    assert again["id"] == nid
    assert api.get(f"/api/bt-sessions/{sid}/compare/{res['id']}").json()["runs"][1]["opened_session_id"] == nid

    drive(api, nid, window, "hour")                                          # watch it: step to the end
    got = api.get(f"/api/bt-sessions/{nid}/trades").json()
    assert len(got) == len(run["trades"]) and len(got) >= 3
    for g, want in zip(got, run["trades"]):
        assert g["source"] == "bot"
        assert (g["entry_time"], g["exit_time"], g["side"], g["entry_price"], g["exit_price"], g["exit_type"],
                g["pnl_usd"]) == (want["entry_time"], want["exit_time"], want["side"], want["entry_price"],
                                  want["exit_price"], want["exit_type"], want["pnl_usd"])
    stored = api.get(f"/api/bt-sessions/{sid}/compare/{res['id']}/runs/{run['key']}/decisions").json()
    watched = served(api, nid)
    assert [d["id"] for d in watched] == [d["id"] for d in stored]
    for g, w in zip(watched, stored):
        # the replay's journal links trades; the stored offline records do not
        assert {**g, "trade_id": None} == {**w, "trade_id": None}
    assert api.get(f"/api/bt-sessions/{nid}").json()["account"]["balance"] == run["stats"]["final_balance"]


def test_unknown_compare_ids_are_404(api, compare_session):
    sid, _ = compare_session
    assert api.get(f"/api/bt-sessions/{sid}/compare/nope").status_code == 404
    assert api.post(f"/api/bt-sessions/{sid}/compare/nope/runs/a/replay").status_code == 404
    assert api.get(f"/api/bt-sessions/{sid}/compare/..%2F..%2Fsession/runs/a/decisions").status_code == 404


# ---- the brief list and one record in full --------------------------------------------------

def test_the_brief_list_leaves_out_inputs_and_one_record_comes_back_in_full(api, run10h):
    sid, _, _ = run10h
    full = served(api, sid)
    brief = api.get(f"/api/bt-sessions/{sid}/decisions?brief=true").json()["decisions"]
    assert [b["id"] for b in brief] == [f["id"] for f in full]
    assert all(b["inputs"] == [] for b in brief)
    assert any(f["inputs"] for f in full)
    # everything else is the same, so the chart can use the brief list on its own
    for b, f in zip(brief, full):
        assert {**b, "inputs": f["inputs"]} == f
    entry = next(f for f in full if f["kind"] == "entry")
    one = api.get(f"/api/bt-sessions/{sid}/decisions/{entry['id']}")
    assert one.status_code == 200 and one.json() == entry
    assert api.get(f"/api/bt-sessions/{sid}/decisions/continuation:1:0").status_code == 404


def test_a_run_from_before_decision_records_gets_them_when_first_read(api, mnq, run10h):
    sid, window, _ = run10h
    want = served(api, sid)
    assert want
    autopilot_service.forget(sid)
    autopilot_service._decisions_path(sid).unlink()          # what a G10a session looks like on disk
    got = served(api, sid)
    assert [g["id"] for g in got] == [w["id"] for w in want]
    for g, w in zip(got, want):
        assert g == w
