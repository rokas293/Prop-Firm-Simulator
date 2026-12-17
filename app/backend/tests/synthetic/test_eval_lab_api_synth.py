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

    assert [line["job"] for line in client.get("/api/eval-lab/results").json()] == [job_id]
    summary = client.get(f"/api/eval-lab/results/{job_id}").json()
    assert summary["caveat"].startswith("Best of 2 configs") and summary["register"]["jobs"] == 1
    rows = client.get(f"/api/eval-lab/results/{job_id}/grid").json()
    assert [r["risk_usd"] for r in rows] == [250, 1000] and rows[0]["session_arm"] is None
    detail = client.get(f"/api/eval-lab/results/{job_id}/configs/{rows[0]['id']}").json()
    assert detail["gap"] == rows[0]["gap"] and len(detail["days_to_pass_hist"]) == 60
    assert client.get(f"/api/eval-lab/results/{job_id}/configs/nope").status_code == 404
