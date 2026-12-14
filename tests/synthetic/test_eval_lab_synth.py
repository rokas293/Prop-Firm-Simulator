"""The Eval Lab end to end on the synthetic market: refused without parity, parity of A1 against the real engine
(gap-through stop entries and the coin-flip null included), the job, resume, cancel and the register.

The synthetic market has about 39 in-sample trading days, so attempts are 10 days long and the parity sample is
small; the real certificate uses the full sample (parity.SAMPLE_STARTS)."""
from __future__ import annotations

import json
import os

import psutil
import pytest

from propbt.eval_lab import job, parity, register, store
from propbt.eval_lab.grid import GridSpec, validate
from propbt.eval_lab.strategies import get_strategy

pytestmark = pytest.mark.synthetic


def _spec(**changes) -> GridSpec:
    values = {"strategy": "a1", "symbol": "MNQ", "data_version": 1, "risk_usd": (250, 1000), "target_r": (1.0, 2.0),
              "dll_on": (True, False), "consistency": (0.55,), "horizon_days": 10}
    return validate(GridSpec(**{**values, **changes}), get_strategy("a1"))


@pytest.fixture(scope="module")
def lab(synthetic_env, tmp_path_factory):
    directory = tmp_path_factory.mktemp("eval_lab")
    saved, starts = os.environ.get("PROPBT_EVAL_LAB_DIR"), parity.SAMPLE_STARTS
    os.environ["PROPBT_EVAL_LAB_DIR"] = str(directory)
    parity.SAMPLE_STARTS = 4
    try:
        yield directory
    finally:
        parity.SAMPLE_STARTS = starts
        if saved is None:
            del os.environ["PROPBT_EVAL_LAB_DIR"]
        else:
            os.environ["PROPBT_EVAL_LAB_DIR"] = saved


@pytest.fixture(scope="module")
def certificate(lab) -> dict:
    with pytest.raises(parity.NoCertificate):
        job.run(_spec(), log=lambda _: None)
    return parity.run(_spec(), log=lambda _: None, limit=2)


def test_the_engine_and_the_simulator_agree_on_a1(certificate):
    assert certificate["mismatch_examples"] == []
    assert certificate["clean"], certificate["not_covered"]
    shown = certificate["attempts_showing"]
    assert shown["n_entries"] and shown["n_sl"]
    assert any(case["seed"] is not None for case in certificate["cases"])


@pytest.fixture(scope="module")
def finished(certificate) -> dict:
    return job.run(_spec(), log=lambda _: None, limit=2)


def test_a_job_writes_its_preregistration_shards_results_and_register(finished, lab):
    assert finished["status"] == "done"
    directory = job.find(finished["id"])
    document = store.read_json(directory / "results.json")
    assert document["n_nominal"] == len(document["configs"]) == 8
    assert document["register"]["configs_evaluated"] == 8 and "Best of 8 configs" in document["caveat"]
    assert store.read_json(directory / "prereg.json")["configs"] == [c["id"] for c in document["configs"]]
    assert all(c["signals_total"] >= c["signals_skipped"] >= 0 for c in document["configs"])
    assert job.get(finished["id"])["has_results"] and not (directory / "lock").exists()


def test_a_run_again_resumes_from_the_shards_it_has(finished):
    directory = job.find(finished["id"])
    before = store.read_json(directory / "results.json")
    shards = sorted((directory / "shards").glob("*.npz"))
    kept = {p.name: p.stat().st_mtime_ns for p in shards[1:]}
    shards[0].unlink()                        # as if the run had been killed before this one
    again = job.run(_spec(), log=lambda _: None, limit=1)
    assert again["status"] == "done"
    assert {p.name: p.stat().st_mtime_ns for p in shards[1:]} == kept
    assert store.read_json(directory / "results.json")["configs"] == before["configs"]


def test_a_second_sweep_counts_the_first_in_the_register(finished):
    state = job.run(_spec(risk_usd=(250, 500), target_r=(3.0,), dll_on=(True,)), log=lambda _: None, limit=1)
    assert state["status"] == "done" and state["id"] != finished["id"]
    seen = register.summary(get_strategy("a1"))
    assert seen["configs_evaluated"] == 10 and seen["jobs"] == 2


def test_cancel_stops_the_job_and_keeps_what_is_done(certificate, monkeypatch):
    spec = _spec(risk_usd=(750,), target_r=(1.0, 1.5, 3.0), dll_on=(True,))
    *_, directory, _ = job.resolve_spec(spec)
    progress = job._State.progress

    def cancel_after_first(self, done, total):
        progress(self, done, total)
        if self.fields["stage"] == "simulate":
            (directory / "stop").write_text("now", encoding="utf-8")

    monkeypatch.setattr(job._State, "progress", cancel_after_first)
    state = job.run(spec, log=lambda _: None, limit=1)
    assert state["status"] == "cancelled" and len(list((directory / "shards").glob("*.npz"))) >= 1
    assert not (directory / "results.json").exists() and not (directory / "stop").exists()


def test_a_second_copy_of_a_running_job_is_refused(certificate):
    *_, directory, _ = job.resolve_spec(_spec())
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "lock").write_text(
        json.dumps({"pid": os.getpid(), "started": psutil.Process().create_time()}), encoding="utf-8")
    try:
        with pytest.raises(job.JobRunning):
            job.run(_spec(), log=lambda _: None)
    finally:
        (directory / "lock").unlink()
