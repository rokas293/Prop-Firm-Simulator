"""The idea registry (propbt/config/ideas.yaml) and its join with the Eval Lab's results. No market data needed: the
results are stubbed."""
from __future__ import annotations

import yaml
from fastapi.testclient import TestClient

from app.backend.main import app
from app.backend.models import EvalLabIdea
from app.backend.services import eval_lab_service as service

client = TestClient(app)
STAGES = {"written", "pine_screen", "eval_lab", "fresh_data", "paper", "eval_gate"}


def _registry() -> list[dict]:
    return yaml.safe_load(service.IDEAS_PATH.read_text(encoding="utf-8"))["ideas"]


def test_the_registry_follows_the_funnel_rules():
    ideas = _registry()
    assert len({i["id"] for i in ideas}) == len(ideas)
    for idea in ideas:
        assert idea["stage"] in STAGES and idea["status"] in ("active", "killed"), idea["id"]
        assert idea["rules"].strip(), idea["id"]
        # a killed idea says why; an idea still alive has no kill reason
        assert bool(idea["kill_reason"]) == (idea["status"] == "killed"), idea["id"]


def _manifest(strategy: str, name: str, created: str, **settings) -> dict:
    return {"strategy": strategy, "name": name, "created_utc": created, "symbol": "MNQ", "bar_minutes": 5,
            "chart_timezone": "America/New_York", "fill_mode": "level", "data_version": 2, **settings}


def test_strategies_are_named_for_people_not_by_id():
    manifests = [
        _manifest("import_one", "list.csv", "2026-12-17T01:45:02+00:00"),
        _manifest("import_two", "list.csv", "2026-12-17T13:15:27+00:00", fill_mode="bar", data_version=1),
        _manifest("import_three", "other.xlsx", "2026-12-17T13:20:00+00:00"),
        _manifest("import_four", "again.csv", "2026-12-17T14:00:00+00:00"),
        _manifest("import_five", "again.csv", "2026-12-17T15:00:00+00:00"),
    ]
    names = service._names(manifests)
    assert names["a1"] == ("NY opening-range breakout", "A1")
    assert names["session_open"][1] == "E2"
    assert names["import_three"] == ("Imported · other.xlsx", None)
    assert names["import_one"][0] == "Imported · list.csv · MNQ 5m · America/New_York · price levels · data v2"
    assert names["import_two"][0] == "Imported · list.csv · MNQ 5m · America/New_York · bar open/close · data v1"
    same = "Imported · again.csv · MNQ 5m · America/New_York · price levels · data v2"
    assert names["import_four"][0] == f"{same} · 2026-12-17 14:00"
    assert names["import_five"][0] == f"{same} · 2026-12-17 15:00"


def _document(evidence_ids: list[str], n_distinct: int = 16) -> dict:
    return {"evidence_ids": evidence_ids, "n_distinct": n_distinct, "n_nominal": 18,
            "register": {"configs_evaluated": 98, "distinct_outcomes": 60, "jobs": 2, "benchmark": [0.01, 0.201]}}


def test_the_verdict_follows_the_evidence_rule_and_names_no_config():
    none = service._verdict(_document([]))
    assert (none["edge"], none["title"]) == (False, "No edge detected")
    assert "None of the 16 distinct configs" in none["detail"] and "does not prove" in none["detail"]
    one = service._verdict(_document(["r500_t1_dllon_c50"]))
    assert (one["edge"], one["title"]) == (True, "Edge detected")
    assert one["detail"].startswith("1 of 16 distinct configs beats") and "r500" not in one["detail"]
    for verdict in (none, one):
        assert verdict["detail"].count(". ") == 0 and verdict["detail"].endswith(".")     # one sentence


def test_the_caveat_is_one_line_with_the_full_sentences_behind_it():
    words = service._caveat(_document([]), "A1 · NY opening-range breakout")
    assert words["caveat_short"] == "In-sample, best of 98 configs tried: optimistic until out-of-sample confirms."
    assert "evaluated for A1 · NY opening-range breakout across 2 runs" in words["caveat"]
    assert "gap of +20.1 points" in words["caveat"] and "job" not in words["caveat"]


def _line(job: str, strategy: str, symbol: str, created: str, data_version: int = 2) -> dict:
    return {"job": job, "headline": "h", "caveat": "c", "created_utc": created, "current": job == "j_new",
            "spec": {"strategy": strategy, "symbol": symbol, "data_version": data_version}}


def _summary(job: str) -> dict:
    gap = {"j_old": 0.01, "j_new": 0.05}[job]
    return {
        "top": [{"id": f"best_{job}", "risk_usd": 500, "target_r": 1.0, "dll_on": True, "consistency": 0.5,
                 "pass_rate": 0.3, "null_pass_rate": 0.25, "gap": gap, "gap_ci": {"L60": [-0.02, 0.09]},
                 "duplicates": 1, "evidence": False, "signals_total": 10, "signals_skipped": 0, "neighbours": []}],
        "meta": {"first_start": "2021-07-19", "last_start": "2024-07-22"},
        "evidence_ids": [], "n_nominal": 80,
        "verdict": {"edge": False, "title": "No edge detected", "detail": f"detail {job}"},
        "caveat": f"caveat {job}", "caveat_short": f"short {job}",
    }


def test_ideas_carry_the_latest_result_per_symbol_and_list_unlogged_strategies(monkeypatch):
    monkeypatch.setattr(service, "strategies", lambda: [
        {"id": "a1", "name": "A1"}, {"id": "session_open", "name": "Session"},
        {"id": "import_abc", "name": "Imported · list.csv"},
    ])
    monkeypatch.setattr(service, "results", lambda: [
        _line("j_old", "a1", "MNQ", "2026-12-01T00:00:00+00:00"),
        _line("j_new", "a1", "MNQ", "2026-12-14T00:00:00+00:00"),
    ])
    monkeypatch.setattr(service, "result_summary", _summary)
    found = {i["id"]: i for i in client.get("/api/eval-lab/ideas").json()}
    for idea in found.values():
        EvalLabIdea.model_validate(idea)
    (result,) = found["a1"]["results"]
    assert result["job"] == "j_new" and result["strategy"] == "a1" and result["current"] is True
    assert result["best"]["id"] == "best_j_new" and result["best"]["gap"] == 0.05 and result["evidence_count"] == 0
    # the key numbers never travel without their verdict and the best-of-N caveat
    assert result["verdict"]["title"] == "No edge detected" and result["caveat_short"] == "short j_new"
    assert found["session_open"]["results"] == []
    assert (found["a4"]["status"], found["a4"]["stage"], found["a4"]["stage_label"]) == ("killed", "pine_screen", "Native screen")
    assert found["a4"]["code"] == "A4" and found["a4"]["results"] == []
    assert found["import_abc"]["status"] == "unlogged" and found["import_abc"]["stage"] is None
    assert "log" in found["import_abc"]["rules"].lower()
    assert found["import_abc"]["name"] == "Imported · list.csv"


def test_ideas_are_served_without_the_research_extra(monkeypatch):
    def unavailable():
        raise service.Unavailable("the Eval Lab needs the research extra")

    monkeypatch.setattr(service, "strategies", unavailable)
    response = client.get("/api/eval-lab/ideas")
    assert response.status_code == 200
    assert all(i["results"] == [] for i in response.json())
    assert {i["id"] for i in response.json()} == {i["id"] for i in _registry()}


def _pass_lab_document(synthetic: bool = False) -> dict:
    def row(pass_rate: float, gap: float) -> dict:
        return {"risk_usd": 500, "target_r": 3.0, "max_trades": 1, "profit_stop": None, "dll_on": True,
                "consistency": 0.5, "session_arm": "first_signal", "pass_rate": pass_rate,
                "null_pass_rate": pass_rate - gap, "gap": gap, "gap_ci": {"L60": [-0.05, 0.09]}, "evidence": False}

    document = {"headline": "No evidence.", "instruments": {"MNQ": {
        "n_nominal": 640, "start_dates": ["2021-07-19", "2024-07-22"],
        # the highest raw pass rate is not the largest gap: the headline figure is the raw one, with its own gap
        "configs": [row(0.20, 0.087), row(0.241, 0.026), row(0.15, 0.01)]}}}
    return {**document, "synthetic": True} if synthetic else document


def test_the_pass_lab_idea_shows_the_best_raw_pass_rate_from_the_results_file(monkeypatch):
    monkeypatch.setattr(service, "strategies", list)
    monkeypatch.setattr(service, "results", list)
    monkeypatch.setattr(service.pass_lab_service, "load_results", lambda: (_pass_lab_document(), "results"))
    found = {i["id"]: i for i in client.get("/api/eval-lab/ideas").json()}
    idea = found["session_open"]
    assert (idea["code"], idea["stage_label"], idea["from_pass_lab"]) == ("E2", "Pass Lab (E2)", True)
    (row,) = idea["pass_lab"]
    assert (row["symbol"], row["data_version"], row["n_configs"]) == ("MNQ", 1, 640)
    assert row["best"]["pass_rate"] == 0.241 and row["best"]["gap"] == 0.026 and row["best"]["gap_ci"]["L60"] == [-0.05, 0.09]
    assert "best of 640 configs" in row["caveat_short"]
    assert found["a1"]["pass_lab"] == [] and found["a1"]["from_pass_lab"] is False


def test_a_synthetic_fixture_is_never_shown_as_e2(monkeypatch):
    monkeypatch.setattr(service, "strategies", list)
    monkeypatch.setattr(service, "results", list)
    for loaded in ((_pass_lab_document(synthetic=True), "fixture"), (_pass_lab_document(synthetic=True), "results")):
        monkeypatch.setattr(service.pass_lab_service, "load_results", lambda loaded=loaded: loaded)
        idea = next(i for i in client.get("/api/eval-lab/ideas").json() if i["id"] == "session_open")
        assert idea["pass_lab"] == [] and idea["from_pass_lab"] is True


def test_preview_refuses_a_spec_the_job_would_refuse():
    spec = {"strategy": "a1", "symbol": "MNQ", "data_version": 2, "risk_usd": [250], "target_r": [2.0], "seeds": 5}
    response = client.post("/api/eval-lab/jobs/preview", json=spec)
    assert response.status_code in (422, 503)         # 503: the research extra is not installed here
    if response.status_code == 422:
        assert "random-entry seeds" in response.json()["detail"]
