"""The Pass Lab API, read over a generated fixture. Tests point both paths at tmp_path, so nothing here reads the real
reports/E2 folder, and no test may start the engine: replay is wired but off."""
from __future__ import annotations

import json
import shutil

import pytest
from fastapi.testclient import TestClient

from app.backend.main import app
from app.backend.services import pass_lab_service
from propbt.research.pass_lab.fixture import write_fixture


@pytest.fixture(scope="module")
def fixture_file(tmp_path_factory):
    return write_fixture(tmp_path_factory.mktemp("pass_lab") / "fixture.json")


@pytest.fixture
def paths(tmp_path, monkeypatch, fixture_file):
    real, fake = tmp_path / "results" / "pass_lab.json", tmp_path / "pass_lab.synthetic.json"
    shutil.copy(fixture_file, fake)
    monkeypatch.setenv("PROPBT_PASS_LAB_RESULTS", str(real))
    monkeypatch.setenv("PROPBT_PASS_LAB_FIXTURE", str(fake))
    return real, fake


@pytest.fixture
def client(paths):
    return TestClient(app)


def _as_real(fake_path, real_path, **changes) -> dict:
    """What the real writer produces: the same document without the synthetic flag."""
    doc = json.loads(fake_path.read_text(encoding="utf-8"))
    doc.pop("synthetic")
    doc["headline"] = "No in-sample evidence that the strategy beats random entries at any tested sizing."
    doc["meta"].update(changes)
    real_path.parent.mkdir(parents=True, exist_ok=True)
    real_path.write_text(json.dumps(doc), encoding="utf-8")
    return doc


def _top_id(client, symbol="MES") -> str:
    return client.get(f"/api/pass-lab/instruments/{symbol}/top10").json()["rows"][0]["id"]


# ---- the synthetic flag --------------------------------------------------------------------------------------

def test_the_fixture_is_served_as_synthetic(client):
    body = client.get("/api/pass-lab/status").json()
    assert body["available"] is True and body["synthetic"] is True and body["source"] == "fixture"
    assert "synthetic" in body["headline"].lower()
    assert {i["symbol"] for i in body["instruments"]} == {"MNQ", "MES"}


def test_real_results_win_over_the_fixture_and_are_not_synthetic(client, paths):
    real, fake = paths
    _as_real(fake, real)
    body = client.get("/api/pass-lab/status").json()
    assert body["synthetic"] is False and body["source"] == "results"
    assert body["headline"].startswith("No in-sample evidence")


def test_a_file_at_the_real_path_that_says_synthetic_still_reads_as_synthetic(client, paths):
    real, fake = paths
    real.parent.mkdir(parents=True)
    shutil.copy(fake, real)
    body = client.get("/api/pass-lab/status").json()
    assert body["source"] == "results" and body["synthetic"] is True


def test_an_unmarked_file_at_the_fixture_path_is_refused_rather_than_shown(client, paths):
    _, fake = paths
    doc = json.loads(fake.read_text(encoding="utf-8"))
    doc.pop("synthetic")
    fake.write_text(json.dumps(doc), encoding="utf-8")
    response = client.get("/api/pass-lab/status")
    assert response.status_code == 500 and "not marked synthetic" in response.json()["detail"]


def test_no_files_is_a_quiet_empty_state(client, paths):
    _, fake = paths
    fake.unlink()
    body = client.get("/api/pass-lab/status").json()
    assert body["available"] is False and body["synthetic"] is False and body["instruments"] == []
    assert client.get("/api/pass-lab/instruments/MNQ/grid").status_code == 404


def test_a_corrupt_file_is_an_error_not_an_empty_state(client, paths):
    _, fake = paths
    fake.write_text("{not json", encoding="utf-8")
    assert client.get("/api/pass-lab/status").status_code == 500
    assert client.get("/api/pass-lab/instruments/MNQ/grid").status_code == 500


def test_a_changed_file_is_picked_up(client, paths):
    real, fake = paths
    assert client.get("/api/pass-lab/status").json()["synthetic"] is True
    _as_real(fake, real)
    assert client.get("/api/pass-lab/status").json()["synthetic"] is False
    real.unlink()
    assert client.get("/api/pass-lab/status").json()["synthetic"] is True


# ---- staleness -----------------------------------------------------------------------------------------------

def test_a_fixture_is_never_called_stale(client):
    assert client.get("/api/pass-lab/status").json()["stale_reasons"] == []


def test_real_results_from_other_inputs_are_stale_and_say_why(client, paths):
    real, fake = paths
    _as_real(fake, real, engine_convention=2, rules_version=2)
    reasons = client.get("/api/pass-lab/status").json()["stale_reasons"]
    assert any("engine convention 2" in r for r in reasons)
    assert any("rules version 2" in r for r in reasons)
    assert any("frozen inputs" in r for r in reasons)


# ---- grid, top 10, config ------------------------------------------------------------------------------------

@pytest.mark.parametrize("symbol, distinct", [("MNQ", 384), ("MES", 480)])
def test_the_grid_is_every_config_with_duplicates_marked(client, symbol, distinct):
    rows = client.get(f"/api/pass-lab/instruments/{symbol}/grid").json()
    assert len(rows) == 640
    assert sum(r["duplicate_of"] is None for r in rows) == distinct
    assert {r["session_arm"] for r in rows} == {"first_signal", "ny_only"}
    assert "accounts_curve" not in rows[0]


def test_the_top_10_carries_its_caveat_and_is_ranked_by_gap(client):
    body = client.get("/api/pass-lab/instruments/MES/top10").json()
    assert body["caveat"] == "best of 640 configs, in-sample: optimistic until OOS confirms."
    gaps = [r["gap"] for r in body["rows"]]
    assert len(gaps) == 10 and gaps == sorted(gaps, reverse=True)
    assert all(r["duplicate_of"] is None for r in body["rows"])
    assert all(r["neighbours"] for r in body["rows"])


def test_config_detail_has_every_chart_input(client):
    body = client.get(f"/api/pass-lab/instruments/MES/configs/{_top_id(client)}").json()
    assert len(body["days_to_pass_hist"]) == 60 and len(body["null_days_to_pass_hist"]) == 60
    assert len(body["accounts_curve"]) == 10 and len(body["null_accounts_curve_independent"]) == 10
    assert set(body["fail_split"]) == {"passed", "mll", "dll_dead", "timeout", "timeout_target_hit"}
    assert set(body["gap_ci"]) == {"L60", "L20", "L120"}
    assert body["gap"] == pytest.approx(body["pass_rate"] - body["null_pass_rate"])


def test_serving_changes_no_number(client, paths):
    _, fake = paths
    source = json.loads(fake.read_text(encoding="utf-8"))["instruments"]["MES"]["configs"][17]
    body = client.get(f"/api/pass-lab/instruments/MES/configs/{source['id']}").json()
    for name in ("gap", "pass_rate", "null_pass_rate", "gap_ci", "fail_split", "accounts_curve", "days_to_pass_hist", "duplicates"):
        assert body[name] == source[name]


BILLING_WORDS = ("billing", "period_price", "cost_per_pass")


def _keys(value, found=None):
    found = set() if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            found.add(key)
            _keys(item, found)
    elif isinstance(value, list):
        for item in value:
            _keys(item, found)
    return found


def test_no_response_carries_a_billing_or_cost_per_pass_figure_though_the_results_file_keeps_them(client, paths):
    _, fake = paths
    stored = json.loads(fake.read_text(encoding="utf-8"))["instruments"]["MES"]["configs"][0]
    assert any(word in key for key in stored for word in BILLING_WORDS)       # computed and kept in the file
    config = _top_id(client)
    responses = [
        client.get("/api/pass-lab/status"),
        client.get("/api/pass-lab/instruments/MES/grid"),
        client.get("/api/pass-lab/instruments/MES/top10"),
        client.get(f"/api/pass-lab/instruments/MES/configs/{config}"),
        client.get(f"/api/pass-lab/instruments/MES/configs/{config}", params={"period_price": 50}),   # an old client's query is ignored
    ]
    for response in responses:
        assert response.status_code == 200, response.url
        leaked = [key for key in _keys(response.json()) if any(word in key for word in BILLING_WORDS)]
        assert leaked == [], (response.url, leaked)


# ---- Amendment 2, report-only --------------------------------------------------------------------------------

def test_the_report_only_fields_are_served_as_written(client, paths):
    _, fake = paths
    source = json.loads(fake.read_text(encoding="utf-8"))["instruments"]
    body = client.get("/api/pass-lab/status").json()
    for summary in body["instruments"]:
        written = source[summary["symbol"]]
        assert summary["placebo"] == written["placebo"]
        assert summary["max_t"] == written["max_t"]
        assert summary["gross_r"] == written["gross_r"]
        assert len(summary["gross_r"]) == 8 and len(summary["placebo"]["rotation_values"]) == 20


def test_both_sides_of_the_placebo_label_are_exercised(client):
    by_symbol = {i["symbol"]: i for i in client.get("/api/pass-lab/status").json()["instruments"]}
    assert by_symbol["MES"]["placebo"]["above_rotations"] is False and by_symbol["MES"]["placebo"]["label"].startswith("not distinguishable")
    assert by_symbol["MNQ"]["placebo"]["above_rotations"] is True and by_symbol["MNQ"]["placebo"]["label"].startswith("above its 20")


def test_every_top_10_row_has_its_stressed_values_placebo_range_and_t(client):
    for row in client.get("/api/pass-lab/instruments/MES/top10").json()["rows"]:
        assert row["stress"]["gap"] == pytest.approx(row["stress"]["pass_rate"] - row["stress"]["null_pass_rate"])
        assert row["placebo_gap_range"][0] <= row["placebo_gap_range"][1]
        assert row["t"] is not None and "anti_a_gap" in row


def test_the_oos_top_3_is_named_only_with_evidence(client, paths):
    _, fake = paths
    pooled = client.get("/api/pass-lab/status").json()["pooled"]
    assert pooled["oos_eligible"] is True and len(pooled["top3"]) == 3


@pytest.mark.parametrize("path", ["/api/pass-lab/instruments/ZZZ/grid", "/api/pass-lab/instruments/ZZZ/top10",
                                  "/api/pass-lab/instruments/MES/configs/nope", "/api/pass-lab/instruments/ZZZ/configs/nope"])
def test_unknown_things_are_404(client, path):
    assert client.get(path).status_code == 404


# ---- sample replay: wired, off -------------------------------------------------------------------------------

def test_status_says_replay_is_off_and_why(client):
    rerun = client.get("/api/pass-lab/status").json()["sample_rerun"]
    assert rerun["enabled"] is False and "synthetic" in rerun["reason"]


@pytest.mark.parametrize("outcome", ["passed", "failed"])
def test_a_sample_request_on_the_fixture_is_refused_with_a_reason(client, outcome):
    response = client.post(f"/api/pass-lab/instruments/MES/configs/{_top_id(client)}/samples/{outcome}")
    assert response.status_code == 409 and "synthetic" in response.json()["detail"]


def test_a_sample_request_is_also_refused_on_real_results_for_now(client, paths):
    real, fake = paths
    doc = _as_real(fake, real)
    config = doc["instruments"]["MES"]["top10"][0]["id"]
    assert client.get("/api/pass-lab/status").json()["sample_rerun"]["enabled"] is False
    assert client.post(f"/api/pass-lab/instruments/MES/configs/{config}/samples/passed").status_code == 409


def test_the_sample_route_validates_before_it_refuses(client, paths):
    _, fake = paths
    config = _top_id(client)
    assert client.post(f"/api/pass-lab/instruments/MES/configs/{config}/samples/maybe").status_code == 422
    assert client.post("/api/pass-lab/instruments/MES/configs/nope/samples/passed").status_code == 404
    rows = json.loads(fake.read_text(encoding="utf-8"))["instruments"]["MES"]["configs"]
    never = next(r for r in rows if r["sample_start"]["passed"] is None)
    response = client.post(f"/api/pass-lab/instruments/MES/configs/{never['id']}/samples/passed")
    assert response.status_code == 404 and "no passed attempt" in response.json()["detail"]


def test_the_service_cannot_start_the_engine():
    """Nothing that can run a backtest or read bars is reachable from this module."""
    source = open(pass_lab_service.__file__, encoding="utf-8").read()
    for word in ("run_backtest", "run_combine_attempt", "load_in_sample", "load_ohlcv", "write_run_bundle", "bt_session_service",
                 "pass_lab.cache", "pass_lab.parity", "pass_lab.signals"):
        assert word not in source
    assert pass_lab_service.SAMPLE_RERUN_ENABLED is False
