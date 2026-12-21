"""The screen's queue and its chain into the Eval Lab: ordering, isolation of failures, resuming, and every refusal of
a chain. The engine runs and the process pool are replaced (the pool by a plain loop), so no market data is needed;
the real glue on the synthetic market is in tests/synthetic/test_screen_synth.py."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from propbt.engine.events import FillType, Side
from propbt.eval_lab import store, workers
from propbt.eval_lab.screen import chain, queue, registry
from propbt.eval_lab.screen import idea as ideas
from propbt.eval_lab.screen import run as screen_run
from propbt.eval_lab.screen.idea import ScreenRefused
from propbt.reporting.metrics import Trade

KILL = "kill: {min_trades: 5, min_pf: 1.15, max_best_year_share: 1.0}"


def block(id_: str, strategy: str, *, purpose: str = "screen", extra: str = "", hash_: str = "aaaaaaaaaaaa") -> str:
    return f"""```screen
id: {id_}
strategy: {strategy}
purpose: {purpose}
instruments: [MNQ]
data_version: 1
contracts: 1
{KILL}
params_hash: {hash_}
{extra}```"""


def log_text(*blocks: str) -> str:
    sections = "\n".join(f"### {b.split('id: ')[1].split(chr(10))[0]} — idea\n- rules\n\n{b}\n" for b in blocks)
    return f"# log\n\n{sections}\n## End\n"


@pytest.fixture
def repo(tmp_path: Path):
    def make(*blocks: str) -> Path:
        for args in (["init", "-q"],):
            subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
        path = tmp_path / "EXPERIMENT_LOG.md"
        path.write_text(log_text(*blocks), encoding="utf-8", newline="")
        for args in (["add", "."], ["commit", "-q", "-m", "log"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True,
                           capture_output=True)
        return path
    return make


def trade(day: int, pnl: float) -> Trade:
    ts = pd.Timestamp("2022-01-03 15:00", tz="UTC") + pd.Timedelta(days=day)
    return Trade("MNQ", Side.LONG, 1, ts, 100.0, ts + pd.Timedelta(hours=1), 101.0, FillType.TAKE_PROFIT, 1.3, pnl,
                 None, None, None, None, None)


class Fake(registry.ScreenStrategy):
    code_files = ()

    def __init__(self, id_: str, hash_: str = "aaaaaaaaaaaa", pnls: list[float] | None = None, fail: bool = False):
        self.id, self._hash, self._pnls, self._fail = id_, hash_, pnls, fail

    def params(self):
        return {}

    def params_hash(self):
        return self._hash

    def trades(self, bars, instrument, data_version):
        if self._fail:
            raise RuntimeError("engine blew up")
        return [trade(i, p) for i, p in enumerate(self._pnls or [])]


WINNER = [30.0, -10.0] * 6        # 12 trades, PF 3
LOSER = [10.0, -30.0] * 6


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_EVAL_LAB_DIR", str(tmp_path / "lab"))
    monkeypatch.setattr(screen_run, "load_in_sample", lambda instrument, data_version: pd.DataFrame({"x": [1]}))

    def in_process(fn, tasks, on_done=lambda a, r: None, should_stop=lambda: False, log=print, limit=None):
        for args in tasks:
            on_done(args, fn(*args))

    monkeypatch.setattr(workers, "run_tasks", in_process)


def install(monkeypatch, *fakes: Fake):
    for fake in fakes:
        monkeypatch.setitem(registry.REGISTRY, fake.id, lambda f=fake: f)


def test_ideas_run_in_order_and_one_failure_or_refusal_does_not_stop_the_rest(repo, monkeypatch, tmp_path):
    log = repo(block("Z1", "z1"), block("Z2", "z2"), block("Z3", "nothing"), block("Z4", "z4"))
    install(monkeypatch, Fake("z1", pnls=WINNER), Fake("z2", fail=True), Fake("z4", pnls=LOSER))
    seen: list[str] = []
    state = queue.run(["z1", "z2", "z3", "z4"], "MNQ", log_path=log, log=seen.append, today=dt.date(2026, 12, 21),
                      state_path=tmp_path / "state.json")
    items = state["items"]
    assert items["z1"]["status"] == "screened" and items["z1"]["verdict"] == "SURVIVES THE SCREEN"
    assert items["z2"]["status"] == "failed" and "engine blew up" in items["z2"]["message"]
    assert items["z3"]["status"] == "refused" and "no screen strategy" in items["z3"]["message"]
    assert items["z4"]["status"] == "screened" and items["z4"]["verdict"] == "KILLED"
    text = log.read_text(encoding="utf-8")
    assert [h for h in ("Z1", "Z2", "Z3", "Z4") if f"#### {h} native screen — MNQ — " in text] == ["Z1", "Z4"]
    order = [line.split(":")[0] for line in seen if line.split(":")[0] in {"z1", "z2", "z3", "z4"}]
    assert order.index("z1") < order.index("z4")
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert saved["items"].keys() == items.keys() and "finished_utc" in saved
    assert not (screen_run.screens_dir() / queue.LOCK_DIRNAME / "lock").exists()


def test_a_second_run_resumes_where_the_first_stopped(repo, monkeypatch, tmp_path):
    log = repo(block("Z1", "z1"), block("Z2", "z2"))
    install(monkeypatch, Fake("z1", pnls=WINNER), Fake("z2", fail=True))
    queue.run(["z1", "z2"], "MNQ", log_path=log, log=lambda _: None, state_path=tmp_path / "a.json")
    install(monkeypatch, Fake("z1", pnls=WINNER), Fake("z2", pnls=WINNER))      # the failure is fixed
    state = queue.run(["z1", "z2"], "MNQ", log_path=log, log=lambda _: None, state_path=tmp_path / "b.json")
    assert state["items"]["z1"]["message"] == "already has its result"
    assert state["items"]["z2"]["status"] == "screened" and state["items"]["z2"]["verdict"]
    assert log.read_text(encoding="utf-8").count("#### Z1 native screen") == 1


def test_the_queue_refuses_to_start_twice_at_once(repo, monkeypatch, tmp_path):
    from propbt.eval_lab import job

    log = repo(block("Z1", "z1"))
    install(monkeypatch, Fake("z1", pnls=WINNER))
    lock_dir = screen_run.screens_dir() / queue.LOCK_DIRNAME
    job._take_lock(lock_dir)                                  # this process holds it
    with pytest.raises(job.JobRunning):
        queue.run(["z1"], "MNQ", log_path=log, log=lambda _: None, state_path=tmp_path / "s.json")
    (lock_dir / "lock").unlink()


def test_with_chain_every_screened_idea_goes_to_the_chain_which_does_the_refusing(repo, monkeypatch, tmp_path):
    log = repo(block("Z1", "z1"), block("Z2", "z2"))
    install(monkeypatch, Fake("z1", pnls=WINNER), Fake("z2", pnls=LOSER))
    calls: list[str] = []

    def fake_chain(selector, instrument, **kwargs):
        calls.append(selector)
        if selector == "z2":
            raise ScreenRefused("only a survivor is chained")
        return {"chained": True}

    monkeypatch.setattr(chain, "run", fake_chain)
    state = queue.run(["z1", "z2"], "MNQ", chain_survivors=True, log_path=log, log=lambda _: None,
                      state_path=tmp_path / "s.json")
    assert calls == ["z1", "z2"]
    assert state["items"]["z1"]["chain"] == "chained"
    assert state["items"]["z2"]["chain"].startswith("not chained: only a survivor")


# --- the chain's refusals -------------------------------------------------------------------------------------------

GRID = "chain: {risk_usd: [500], target_r: [1.0], dll_on: [true], consistency: [0.55], horizon_days: 10}\n"


def saved_verdict(idea, verdict: str) -> None:
    store.write_json(screen_run.result_path(idea, "MNQ"), {"result": {"verdict": verdict}})


def test_a_chain_goes_ahead_for_a_surviving_screen_idea_with_a_logged_grid(repo):
    log = repo(block("Z1", "a1", extra=GRID))
    found = ideas.find("Z1", log)
    saved_verdict(found, "SURVIVES THE SCREEN")
    idea, spec = chain.require("Z1", "MNQ", log)
    assert (spec.strategy, spec.symbol, spec.data_version, spec.risk_usd, spec.target_r) == ("a1", "MNQ", 1, (500,), (1.0,))
    assert idea.id == "Z1"


@pytest.mark.parametrize("what, make, message", [
    ("cross-check", lambda: block("Z1", "a1", purpose="cross-check", extra=GRID), "never chains"),
    ("no grid", lambda: block("Z1", "a1"), "no chain grid"),
    ("grid sets the strategy", lambda: block("Z1", "a1", extra="chain: {strategy: a1, risk_usd: [500], target_r: [1.0]}\n"),
     "must not set"),
    ("bad grid", lambda: block("Z1", "a1", extra="chain: {risk_usd: [-5], target_r: [1.0]}\n"), "does not validate"),
    ("no EvalStrategy", lambda: block("Z1", "zed", extra=GRID), "no strategy 'zed'"),
])
def test_a_chain_is_refused(repo, what, make, message):
    log = repo(make())
    found = ideas.find("Z1", log)
    saved_verdict(found, "SURVIVES THE SCREEN")
    with pytest.raises(ScreenRefused, match=message):
        chain.require("Z1", "MNQ", log)


def test_a_chain_needs_a_screen_result_that_survived_and_no_chain_result_yet(repo):
    log = repo(block("Z1", "a1", extra=GRID))
    found = ideas.find("Z1", log)
    with pytest.raises(ScreenRefused, match="no native screen result"):
        chain.require("Z1", "MNQ", log)
    saved_verdict(found, "KILLED")
    with pytest.raises(ScreenRefused, match="only a survivor"):
        chain.require("Z1", "MNQ", log)
    saved_verdict(found, "SURVIVES THE SCREEN")
    ideas.append_result(found, "MNQ", ideas.result_heading("Z1", "MNQ", chain.KIND) + "2026-12-21\n- done", log, chain.KIND)
    with pytest.raises(ScreenRefused, match="already has an Eval Lab chain result"):
        chain.require("Z1", "MNQ", log)


def test_the_chain_text_states_parity_the_headline_and_the_best_of_n_count(repo):
    log = repo(block("Z1", "a1", extra=GRID))
    found = ideas.find("Z1", log)
    document = {"n_nominal": 4, "spec": {"seeds": 20}, "headline": "Best config x: gap +1.0 points",
                "caveat": "Best of 4 configs.", "register": {"configs_evaluated": 9, "distinct_outcomes": 7, "jobs": 2}}
    certificate = {"expected": 1260, "mismatches": 0, "not_bit_identical": 0}
    text = chain.markdown(found, "MNQ", document, certificate, "abc123", dt.date(2026, 12, 21))
    assert text.startswith("#### Z1 Eval Lab chain — MNQ — 2026-12-21")
    assert "1260 attempts, 0 mismatches" in text and "gap +1.0 points" in text and "9 configs, 7 distinct" in text
