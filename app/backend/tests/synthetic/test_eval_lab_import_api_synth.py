"""Importing over the API on the synthetic market: the report, the same file twice, deleting, and the refusals."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app.backend.main import app
from propbt.data.loader import load_ohlcv
from propbt.eval_lab import store, trades
from tests.synthetic.test_eval_lab_trades_synth import BAR_MINUTES, TZ, _export, _rows

pytestmark = pytest.mark.synthetic
client = TestClient(app)
QUERY: dict[str, str | int] = {"filename": "list.csv", "timezone": TZ, "symbol": "MNQ", "data_version": 1, "bar_minutes": BAR_MINUTES}


@pytest.fixture(scope="module")
def lab(synthetic_env, tmp_path_factory):
    saved = os.environ.get("PROPBT_EVAL_LAB_DIR")
    os.environ["PROPBT_EVAL_LAB_DIR"] = str(tmp_path_factory.mktemp("eval_lab"))
    before = set(trades.import_dir().glob("*.json"))
    try:
        yield
    finally:
        for path in set(trades.import_dir().glob("*.json")) - before:
            path.unlink()
        if saved is None:
            del os.environ["PROPBT_EVAL_LAB_DIR"]
        else:
            os.environ["PROPBT_EVAL_LAB_DIR"] = saved


@pytest.fixture(scope="module")
def export(synthetic_env, tmp_path_factory) -> bytes:
    path = tmp_path_factory.mktemp("export") / "list.csv"
    rows = _rows(load_ohlcv("MNQ"))[:-1]       # one trade fewer than the sibling module's file, so not its import
    _export(path, rows)
    return path.read_bytes()


def _post(content: bytes, **changes: str | int):
    params: dict[str, str | int] = {**QUERY, **changes}
    return client.post("/api/eval-lab/imports", params=params, content=content)


def test_the_same_file_and_settings_is_the_same_import(lab, export):
    first = _post(export).json()
    report = first["reconciliation"]
    assert not first["reused"] and first["n_results"] == 0
    assert report["matched_trades"] == report["trades"] and report["matched_share"] == 1.0
    assert report["totals_rows"] == [{
        "label": "All trades", "trades": report["trades"], "our_points": report["our_total_points"],
        "tradingview_points": report["their_total_points"], "difference_points": report["total_diff_points"],
    }]
    assert report["fill_mode_used"] == "bar" and first["label"] == "Imported · list.csv"

    for asked in ({"filename": "renamed.csv"}, {"fill_mode": "bar"}):      # `auto` had picked bar fills
        again = _post(export, **asked).json()
        assert again["reused"] and again["id"] == first["id"] and again["name"] == "list.csv"
    assert [i["id"] for i in client.get("/api/eval-lab/imports").json()].count(first["id"]) == 1


def test_the_same_file_with_other_settings_is_a_new_import_named_by_them(lab, export):
    first = _post(export).json()
    other = _post(export, timezone="US/Eastern").json()      # the same instants, asked for differently
    assert not other["reused"] and other["id"] != first["id"]
    assert other["label"] == "Imported · list.csv · MNQ 5m · US/Eastern · bar open/close · data v1"
    stored = {i["id"]: i["label"] for i in client.get("/api/eval-lab/imports").json()}
    assert stored[first["id"]] == f"Imported · list.csv · MNQ 5m · {TZ} · bar open/close · data v1"
    assert _post(export, timezone="US/Eastern").json()["reused"]
    assert client.delete(f"/api/eval-lab/imports/{other['id']}").status_code == 200


def test_deleting_keeps_the_register(lab, export):
    first = _post(export).json()

    folder = store.import_root() / first["strategy"]
    (folder / "params" / "cache").mkdir(parents=True)
    (folder / "register.jsonl").write_text('{"kept": true}\n', encoding="utf-8")
    gone = client.delete(f"/api/eval-lab/imports/{first['id']}")
    assert gone.json() == {"id": first["id"], "deleted_results": 0}
    assert not trades.manifest_path(first["id"]).exists() and not (folder / "params").exists()
    assert (folder / "register.jsonl").read_text(encoding="utf-8") == '{"kept": true}\n'
    assert client.delete(f"/api/eval-lab/imports/{first['id']}").status_code == 404

    back = _post(export).json()
    assert back["id"] == first["id"] and not back["reused"]


def test_delete_is_refused_while_a_run_on_it_is_going(lab, export, monkeypatch):
    stored = _post(export).json()
    running = {"spec": {"strategy": stored["strategy"]}, "status": "running", "has_results": False}
    monkeypatch.setattr("propbt.eval_lab.job.list_jobs", lambda: [running])
    refused = client.delete(f"/api/eval-lab/imports/{stored['id']}")
    assert refused.status_code == 409 and "still going" in refused.json()["detail"]
    assert trades.manifest_path(stored["id"]).exists()


def test_refusals_carry_their_numbers_and_unreadable_files_are_not_errors(lab, synthetic_env, tmp_path):
    path = tmp_path / "off.csv"
    _export(path, _rows(load_ohlcv("MNQ")), shift=60.0)      # every exit 60 points better than our bars
    refused = _post(path.read_bytes(), fill_mode="bar")
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert detail["message"].startswith("not reconciled (bar fills")
    assert detail["reconciliation"]["totals_rows"][0]["difference_points"] != 0
    assert detail["reconciliation"]["unmatched"] == [] and detail["reconciliation"]["unmatched_by_reason"] == {}
    broken = _post(b"not a zip", filename="x.xlsx")
    assert broken.status_code == 422 and "could not be read" in broken.json()["detail"]
    zone = _post(b"a,b\n1,2\n", filename="x.csv", timezone="Nowhere/City")
    assert zone.status_code == 422 and zone.json()["detail"] == "unknown timezone 'Nowhere/City'"
    assert client.delete("/api/eval-lab/imports/..%2f..").status_code == 404
    assert client.delete("/api/eval-lab/imports/000000000000").status_code == 404
