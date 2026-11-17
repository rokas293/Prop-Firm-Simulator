"""The inputs E2 was pre-registered against cannot change silently."""
from __future__ import annotations

import json

import pytest

from propbt.config import PROJECT_ROOT
from propbt.research.pass_lab.freeze import (
    MANIFEST_PATH, FrozenInputsChanged, changed_inputs, input_manifest, require_frozen,
)


def test_a_changed_file_a_new_file_and_a_changed_version_are_all_reported():
    frozen = {"files": {"a": "1", "b": "2"}, "versions": {"pandas": "2.2"}}
    now = {"files": {"a": "9", "c": "3"}, "versions": {"pandas": "3.0"}}
    assert changed_inputs(frozen, now) == ["files: a", "files: b", "files: c", "versions: pandas"]


def test_identical_inputs_report_nothing():
    same = {"files": {"a": "1"}, "data": {"x": "2"}, "versions": {"pandas": "2.2"}}
    assert changed_inputs(same, json.loads(json.dumps(same))) == []


def test_the_manifest_covers_the_engine_the_strategy_the_rules_and_the_policy():
    files = input_manifest(include_data=False)["files"]
    for rel in ("propbt/engine/stepper.py", "propbt/engine/broker.py", "propbt/engine/prop_rules.py",
                "propbt/strategy/session_open.py", "propbt/data/sessions.py", "propbt/sim/combine.py",
                "propbt/config/strategy_session_open.yaml", "propbt/config/prop_rules.yaml",
                "propbt/research/pass_lab/policy.py", "propbt/research/pass_lab/grid.py"):
        assert rel in files


@pytest.mark.needs_data
@pytest.mark.skipif(not (PROJECT_ROOT / "MNQ_1m.parquet").exists(), reason="market data is not in the repo")
def test_the_repo_matches_the_committed_manifest():
    require_frozen()


@pytest.mark.needs_data
def test_require_frozen_refuses_a_changed_input(tmp_path):
    stale = {"files": {"propbt/engine/stepper.py": "not the real hash"}}
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(stale), encoding="utf-8")
    with pytest.raises(FrozenInputsChanged, match="stepper"):
        require_frozen(path)


def test_the_manifest_file_is_committed_next_to_the_prereg():
    assert MANIFEST_PATH.parent == PROJECT_ROOT / "docs" / "experiments"
