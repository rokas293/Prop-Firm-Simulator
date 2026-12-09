"""/api/health: always 200, build identity from env, data presence by existence checks only."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.backend.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for name in ("PROPBT_VERSION", "PROPBT_GIT_SHA", "PROPBT_NEWS_EVENTS_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PROPBT_DATA_DIR", str(tmp_path))


def test_empty_data_dir_is_ok_and_not_present():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["data"] == {"present": False, "symbols": {"MNQ": False, "MES": False, "ZN": False}, "news_events": False}


def test_missing_data_dir_is_still_200(monkeypatch, tmp_path):
    monkeypatch.setenv("PROPBT_DATA_DIR", str(tmp_path / "does-not-exist"))
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["data"]["present"] is False


def test_per_symbol_flags_from_placeholder_files(tmp_path):
    (tmp_path / "MNQ_1m.parquet").write_bytes(b"")
    (tmp_path / "news_events.csv").write_bytes(b"")
    data = client.get("/api/health").json()["data"]
    assert data["present"] is True
    assert data["symbols"] == {"MNQ": True, "MES": False, "ZN": False}
    assert data["news_events"] is True


def test_data_dir_path_is_not_returned(tmp_path):
    assert str(tmp_path) not in client.get("/api/health").text


def test_env_version_and_sha_are_reflected(monkeypatch):
    monkeypatch.setenv("PROPBT_VERSION", "9.9.9")
    monkeypatch.setenv("PROPBT_GIT_SHA", "abc1234")
    body = client.get("/api/health").json()
    assert body["version"] == "9.9.9"
    assert body["git_sha"] == "abc1234"


def test_defaults_without_env():
    body = client.get("/api/health").json()
    assert body["git_sha"] == "unknown"
    assert body["version"] not in ("", None)   # installed package version, or "unknown" when not installed


def test_version_falls_back_to_unknown_when_package_metadata_is_missing(monkeypatch):
    from importlib import metadata

    def _missing(_name):
        raise metadata.PackageNotFoundError

    monkeypatch.setattr(metadata, "version", _missing)
    assert client.get("/api/health").json()["version"] == "unknown"


# ---- demo: synthetic data is detected from the generator's marker file, never from config -----------------------

def test_demo_is_false_without_the_marker(tmp_path):
    (tmp_path / "MNQ_1m.parquet").write_bytes(b"")
    body = client.get("/api/health").json()
    assert body["demo"] is False
    assert body["data"]["present"] is True


def test_demo_is_false_for_a_missing_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("PROPBT_DATA_DIR", str(tmp_path / "does-not-exist"))
    assert client.get("/api/health").json()["demo"] is False


def test_demo_is_true_when_the_marker_is_present(tmp_path):
    (tmp_path / ".synthetic_market.json").write_text("{}")
    assert client.get("/api/health").json()["demo"] is True


def test_demo_is_true_after_the_generator_wrote_the_directory(tmp_path):
    from propbt.data.synthetic import default_spec, write_data_dir

    write_data_dir(tmp_path, default_spec())
    body = client.get("/api/health").json()
    assert body["demo"] is True
    assert body["data"]["present"] is True
    assert str(tmp_path) not in client.get("/api/health").text


def test_demo_ignores_the_environment(monkeypatch):
    for name, value in (("PROPBT_DEMO", "1"), ("DEMO", "true"), ("PROPBT_SYNTHETIC", "1")):
        monkeypatch.setenv(name, value)
    assert client.get("/api/health").json()["demo"] is False
