"""The Eval Lab API over the synthetic market: strategies, a refused and an accepted import, a job refused without
parity, a detached job run to the end, and the result shapes."""
from __future__ import annotations

import os
import time

import pytest
from fastapi.testclient import TestClient

from app.backend.main import app
from propbt.eval_lab import parity
from propbt.eval_lab.grid import GridSpec

pytestmark = pytest.mark.synthetic
client = TestClient(app)

SPEC = {"strategy": "a1", "symbol": "MNQ", "data_version": 1, "risk_usd": [250, 1000], "target_r": [2.0],
        "dll_on": [True], "consistency": [0.55], "horizon_days": 10}


@pytest.fixture(scope="module")
def lab(synthetic_env, tmp_path_factory):
    saved, starts = os.environ.get("PROPBT_EVAL_LAB_DIR"), parity.SAMPLE_STARTS
    os.environ["PROPBT_EVAL_LAB_DIR"] = str(tmp_path_factory.mktemp("eval_lab"))
    parity.SAMPLE_STARTS = 3
    try:
        yield
    finally:
        parity.SAMPLE_STARTS = starts
        if saved is None:
            del os.environ["PROPBT_EVAL_LAB_DIR"]
        else:
            os.environ["PROPBT_EVAL_LAB_DIR"] = saved


def test_strategies_list_the_natives(lab):
    found = {s["id"]: s for s in client.get("/api/eval-lab/strategies").json()}
    assert found["a1"]["dimensions"] == ["target_r"] and found["session_open"]["sizing"] == "risk"
    assert (found["a1"]["name"], found["a1"]["code"]) == ("NY opening-range breakout", "A1")


def test_bad_uploads_and_specs_are_refused(lab):
    query = {"filename": "x.txt", "timezone": "UTC", "symbol": "MNQ", "data_version": 1}
    assert client.post("/api/eval-lab/imports", params=query, content=b"abc").status_code == 422
    assert client.post("/api/eval-lab/imports", params={**query, "filename": "x.csv"}, content=b"").status_code == 422
    assert client.post("/api/eval-lab/imports", params={**query, "filename": "x.csv", "fill_mode": "open"},
                       content=b"abc").status_code == 422
    assert client.post("/api/eval-lab/jobs", json={**SPEC, "seeds": 5}).status_code == 422
    assert client.post("/api/eval-lab/jobs", json={**SPEC, "out_of_sample": True}).status_code == 422
    assert client.get("/api/eval-lab/jobs/000000000000").status_code == 404
    assert client.get("/api/eval-lab/results/..%2f..").status_code == 404


def test_preview_says_in_words_that_parity_comes_first(lab):
    body = client.post("/api/eval-lab/jobs/preview", json=SPEC).json()
    assert body["n_configs"] == 2 and not body["cached"] and body["status"] is None
    assert body["needs_parity"] and "parity check" in body["reason"] and "/" not in body["reason"]
    assert body["parity_command"].startswith("python -m propbt.eval_lab parity")
    assert client.post("/api/eval-lab/jobs/preview", json={**SPEC, "seeds": 5}).status_code == 422


def test_a_job_needs_parity_then_runs_detached_and_serves_its_results(lab):
    refused = client.post("/api/eval-lab/jobs", json=SPEC)
    assert refused.status_code == 409 and "parity" in refused.json()["detail"]
    assert parity.run(GridSpec.from_dict(SPEC), log=lambda _: None, limit=2)["clean"]

    started = client.post("/api/eval-lab/jobs", json=SPEC)
    assert started.status_code == 202, started.text
    job_id = started.json()["id"]
    deadline = time.time() + 300
    while True:
        response = client.get(f"/api/eval-lab/jobs/{job_id}")
        if response.status_code == 200 and response.json()["status"] not in ("queued", "running"):
            break
        assert time.time() < deadline, response.text
        time.sleep(1)
    assert response.json()["status"] == "done", response.text

    lines = client.get("/api/eval-lab/results").json()
    assert [line["job"] for line in lines] == [job_id] and lines[0]["current"] is True
    summary = client.get(f"/api/eval-lab/results/{job_id}").json()
    assert summary["caveat"].startswith("Best of 2 configs") and summary["register"]["jobs"] == 1
    assert "best of 2 configs" in summary["caveat_short"] and summary["strategy_name"] == "NY opening-range breakout"
    assert summary["verdict"]["edge"] is bool(summary["evidence_ids"])
    rows = client.get(f"/api/eval-lab/results/{job_id}/grid").json()
    assert [r["risk_usd"] for r in rows] == [250, 1000] and rows[0]["session_arm"] is None
    detail = client.get(f"/api/eval-lab/results/{job_id}/configs/{rows[0]['id']}").json()
    assert detail["gap"] == rows[0]["gap"] and len(detail["days_to_pass_hist"]) == 60
    assert client.get(f"/api/eval-lab/results/{job_id}/configs/nope").status_code == 404


def test_preview_after_a_run_and_the_sample_attempts_the_engine_replays(lab):
    body = client.post("/api/eval-lab/jobs/preview", json=SPEC).json()
    assert body["cached"] and body["status"] == "done" and not body["needs_parity"] and body["reason"] is None
    job_id = body["job_id"]
    shown = 0
    for row in client.get(f"/api/eval-lab/results/{job_id}/grid").json():
        detail = client.get(f"/api/eval-lab/results/{job_id}/configs/{row['id']}").json()
        for outcome in ("passed", "failed"):
            response = client.get(f"/api/eval-lab/results/{job_id}/configs/{row['id']}/sample/{outcome}")
            if detail["sample_start"][outcome] is None:
                assert response.status_code == 404 and "no" in response.json()["detail"]
                continue
            assert response.status_code == 200, response.text
            sample = response.json()
            # the engine's own day logs: the attempt ends the way the simulator said it did
            assert sample["status"] == outcome and sample["granularity"] == "end_of_day"
            assert sample["start_date"] == detail["sample_start"][outcome] and sample["days"]
            assert sample["days"][0]["date"] == sample["start_date"] or sample["days"][0]["date"] > sample["start_date"]
            assert sample["initial_floor"] < sample["start_balance"] < sample["target_balance"]
            if outcome == "passed":
                assert sample["days"][-1]["end_balance"] >= sample["target_balance"]
            shown += 1
    assert shown
    # the funnel joins A1's registry entry to this job, also on a short horizon (the CI key stays L60 when the block is clipped)
    a1 = next(i for i in client.get("/api/eval-lab/ideas").json() if i["id"] == "a1")
    (latest,) = a1["results"]
    assert latest["job"] == job_id and latest["n_configs"] == 2 and len(latest["best"]["gap_ci"]["L60"]) == 2
    assert latest["current"] is True and latest["first_start"] <= latest["last_start"] and latest["caveat_short"]
    assert client.get(f"/api/eval-lab/results/{job_id}/configs/nope/sample/passed").status_code == 404
    assert client.get(f"/api/eval-lab/results/{job_id}/configs/{row['id']}/sample/neither").status_code == 422
