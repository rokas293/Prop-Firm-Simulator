"""The native screen end to end on the synthetic market: A1 through the real engine, the result written into a
log kept in a throw-away git repo. The synthetic market has about 39 in-sample trading days, so A1 is far under the
200-trade rule: the point here is the plumbing and the numbers' agreement with a direct engine run."""
from __future__ import annotations

import dataclasses
import subprocess

import pytest

from propbt.config import load_prop_rules
from propbt.data import versions
from propbt.eval_lab.screen import idea as ideas
from propbt.eval_lab.screen import registry, report
from propbt.eval_lab.screen import run as screen_run
from propbt.research.a1 import limits_off, run_a1
from propbt.research.pass_lab.guard import load_in_sample
from propbt.strategy.opening_range import load_opening_range_config

pytestmark = pytest.mark.synthetic


def _log(tmp_path):
    block = f"""```screen
id: A1
strategy: a1
purpose: cross-check
instruments: [MNQ]
data_version: 1
contracts: 1
kill: {{min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}}
params_hash: {registry.get("a1").params_hash()}
```"""
    log = tmp_path / "EXPERIMENT_LOG.md"
    log.write_text(f"# log\n\n### A1 — synthetic copy\n- rules\n\n{block}\n\n## End\n", encoding="utf-8", newline="")
    for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "log"]):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True,
                       capture_output=True)
    return log


def test_the_a1_screen_matches_a_direct_engine_run_and_records_itself(synthetic_env, tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_EVAL_LAB_DIR", str(tmp_path / "lab"))
    log = _log(tmp_path)
    before = log.read_text(encoding="utf-8")

    out = screen_run.run("a1", "MNQ", log_path=log, log=lambda _: None)

    config = dataclasses.replace(load_opening_range_config(), symbol="MNQ", contracts=1, risk_dollars=None)
    direct = run_a1(load_in_sample("MNQ", data_version=1), config, limits_off(load_prop_rules()),
                    roll_schedule=versions.roll_schedule("MNQ", 1)).trades
    assert out["result"]["trades"] == len(direct) > 0
    assert out["result"]["net"] == pytest.approx(sum(t.realized_pnl for t in direct))
    assert out["verdict"] == report.KILLED and any("fewer than 200" in r for r in out["reasons"])
    after = log.read_text(encoding="utf-8")
    assert after.startswith(before.split("## End")[0].rstrip()) and after.endswith("## End\n")
    assert "#### A1 native screen — MNQ —" in after and "(cross-check)" in after
    assert ideas.has_result(ideas.find("a1", log), "MNQ", log)


def test_an_edit_to_the_block_after_logging_stops_the_screen(synthetic_env, tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_EVAL_LAB_DIR", str(tmp_path / "lab"))
    log = _log(tmp_path)
    log.write_text(log.read_text(encoding="utf-8").replace("min_trades: 200", "min_trades: 20"), encoding="utf-8",
                   newline="")
    with pytest.raises(ideas.ScreenRefused, match="differs from the committed"):
        screen_run.run("a1", "MNQ", log_path=log, log=lambda _: None)
