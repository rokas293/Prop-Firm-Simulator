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


def _line(job: str, strategy: str, symbol: str, created: str, data_version: int = 2) -> dict:
    return {"job": job, "headline": "h", "caveat": "c", "created_utc": created,
            "spec": {"strategy": strategy, "symbol": symbol, "data_version": data_version}}


def _summary(job: str) -> dict:
    gap = {"j_old": 0.01, "j_new": 0.05}[job]
    return {
        "top": [{"id": f"best_{job}", "pass_rate": 0.3, "null_pass_rate": 0.25, "gap": gap,
                 "gap_ci": {"L60": [-0.02, 0.09]}}],
        "meta": {"bootstrap": {"primary_block": 29}},      # a short horizon clips the block; the key stays L60
        "evidence_ids": [], "n_nominal": 80,
        "headline": f"headline {job}", "caveat": f"caveat {job}",
    }


def test_ideas_carry_the_latest_result_per_symbol_and_list_unlogged_strategies(monkeypatch):
    monkeypatch.setattr(service, "strategies", lambda: [{"id": "a1"}, {"id": "session_open"}, {"id": "import_abc"}])
    monkeypatch.setattr(service, "results", lambda: [
        _line("j_old", "a1", "MNQ", "2026-12-01T00:00:00+00:00"),
        _line("j_new", "a1", "MNQ", "2026-12-14T00:00:00+00:00"),
    ])
    monkeypatch.setattr(service, "result_summary", _summary)
    found = {i["id"]: i for i in client.get("/api/eval-lab/ideas").json()}
    for idea in found.values():
        EvalLabIdea.model_validate(idea)
    (result,) = found["a1"]["results"]
    assert result["job"] == "j_new" and result["best_config_id"] == "best_j_new"
    assert result["gap"] == 0.05 and result["gap_ci"] == [-0.02, 0.09] and result["evidence_count"] == 0
    assert found["session_open"]["results"] == []
    assert found["vwap_mean_reversion"]["status"] == "active"
    assert found["import_abc"]["status"] == "unlogged" and found["import_abc"]["stage"] is None
    assert "log" in found["import_abc"]["rules"].lower()


def test_ideas_are_served_without_the_research_extra(monkeypatch):
    def unavailable():
        raise service.Unavailable("the Eval Lab needs the research extra")

    monkeypatch.setattr(service, "strategies", unavailable)
    response = client.get("/api/eval-lab/ideas")
    assert response.status_code == 200
    assert all(i["results"] == [] for i in response.json())
    assert {i["id"] for i in response.json()} == {i["id"] for i in _registry()}


def test_preview_refuses_a_spec_the_job_would_refuse():
    spec = {"strategy": "a1", "symbol": "MNQ", "data_version": 2, "risk_usd": [250], "target_r": [2.0], "seeds": 5}
    response = client.post("/api/eval-lab/jobs/preview", json=spec)
    assert response.status_code in (422, 503)         # 503: the research extra is not installed here
    if response.status_code == 422:
        assert "random-entry seeds" in response.json()["detail"]
