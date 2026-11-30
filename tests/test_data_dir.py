"""PROPBT_DATA_DIR: where the git-ignored market data is read from."""
from __future__ import annotations

from pathlib import Path

from propbt.config import DATA_DIR_ENV, PROJECT_ROOT, data_dir, load_data_paths
from propbt.strategy.news_spike import load_news_spike_config

STRATEGY_YAML = PROJECT_ROOT / "propbt" / "config" / "strategy.yaml"


def test_default_is_the_data_folder_in_the_project_root(monkeypatch):
    monkeypatch.delenv(DATA_DIR_ENV, raising=False)
    assert data_dir() == PROJECT_ROOT / "data"
    assert load_data_paths()["MNQ"] == PROJECT_ROOT / "data" / "MNQ_1m.parquet"


def test_an_empty_value_means_the_default(monkeypatch):
    monkeypatch.setenv(DATA_DIR_ENV, "")
    assert data_dir() == PROJECT_ROOT / "data"


def test_an_absolute_override_moves_every_symbol_and_the_news_file(monkeypatch, tmp_path):
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path))
    assert data_dir() == tmp_path
    assert load_data_paths()["MES"] == tmp_path / "MES_1m.parquet"
    assert load_news_spike_config(STRATEGY_YAML).events_path == tmp_path / "news_events.csv"


def test_a_relative_override_is_taken_from_the_project_root(monkeypatch):
    monkeypatch.setenv(DATA_DIR_ENV, "elsewhere")
    assert data_dir() == PROJECT_ROOT / "elsewhere"


def test_an_absolute_path_in_data_yaml_is_not_moved(monkeypatch, tmp_path):
    abs_file = (tmp_path / "abs" / "X.parquet").resolve()
    cfg = tmp_path / "data.yaml"
    cfg.write_text(f"symbols:\n  X:\n    path: {abs_file.as_posix()}\n  Y:\n    path: Y.parquet\n", encoding="utf-8")
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path / "d"))
    monkeypatch.setattr("propbt.config.CONFIG_DIR", tmp_path)
    paths = load_data_paths("data.yaml")
    assert paths["X"] == abs_file
    assert paths["Y"] == tmp_path / "d" / "Y.parquet"
