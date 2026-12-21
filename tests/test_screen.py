"""The native screen: its kill rules, its numbers, the "logged first" checks, and the log it writes. No market data."""
from __future__ import annotations

import datetime as dt
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from propbt.engine.events import FillType, Side
from propbt.eval_lab.screen import idea as ideas
from propbt.eval_lab.screen import registry, report
from propbt.eval_lab.screen import run as screen_run
from propbt.eval_lab.screen.idea import Kill, ScreenRefused
from propbt.reporting.metrics import Trade

KILL = Kill(min_trades=200, min_pf=1.15, max_best_year_share=0.5)


def _evaluate(pnl, years=None, kill=KILL):
    pnl = np.array(pnl, dtype=float)
    return report.evaluate(pnl, years if years is not None else [2022] * len(pnl), kill)


def _spread(wins: int, losses: int, win: float, loss: float, years: list[int]):
    """`wins` winners and `losses` losers, dealt out across `years` in turn."""
    pnl = [win] * wins + [-loss] * losses
    return np.array(pnl), [years[i % len(years)] for i in range(len(pnl))]


# --- the kill rules -----------------------------------------------------------------------------------------------

def test_the_trade_count_rule_is_at_least_200():
    pnl, years = _spread(100, 99, 20.0, 10.0, [2021, 2022, 2023])
    few = report.evaluate(pnl, years, KILL)
    pnl, years = _spread(101, 99, 20.0, 10.0, [2021, 2022, 2023])
    enough = report.evaluate(pnl, years, KILL)
    assert few.trades == 199 and any("199 trades" in r for r in few.reasons)
    assert enough.trades == 200 and not any("trades" in r for r in enough.reasons)


def test_the_profit_factor_rule_is_at_least_1_15_after_costs():
    below = _evaluate([114.9] * 100 + [-100.0] * 100, [2021 + i % 3 for i in range(200)])
    at = _evaluate([115.0] * 100 + [-100.0] * 100, [2021 + i % 3 for i in range(200)])
    assert below.pf == pytest.approx(1.149) and any("profit factor 1.149" in r for r in below.reasons)
    assert at.pf == pytest.approx(1.15) and at.verdict == report.SURVIVES and at.reasons == []


def test_the_best_year_rule_is_more_than_half_of_net_profit():
    def run(best_net: float):
        # three years: the best year nets `best_net`, the others split the rest of a net of 1,000
        rest = 1000.0 - best_net
        pnl = [best_net / 100] * 100 + [rest / 200] * 200
        return report.evaluate(np.array(pnl), [2021] * 100 + [2022] * 100 + [2023] * 100, KILL)

    at_half = run(500.0)
    over = run(510.0)
    under = run(490.0)
    assert at_half.best_year_share == pytest.approx(0.5) and at_half.reasons == []
    assert over.best_year_share == pytest.approx(0.51) and any("carries 51.0%" in r for r in over.reasons)
    assert under.reasons == []
    assert at_half.best_year in (2021, 2022, 2023)


def test_the_best_year_rule_needs_a_positive_net():
    losing = _evaluate([10.0] * 100 + [-30.0] * 100, [2021] * 100 + [2022] * 100)
    assert losing.best_year_share is None
    assert not any("carries" in r for r in losing.reasons) and losing.verdict == report.KILLED   # on profit factor


def test_nothing_lost_is_a_profit_factor_of_none_and_not_a_kill_on_pf():
    result = _evaluate([5.0] * 250, [2021 + i % 3 for i in range(250)])
    assert result.pf is None and not any("profit factor" in r for r in result.reasons)


def test_numbers_by_year_and_the_bootstrap_are_deterministic():
    pnl = np.array([30.0, -10.0, 20.0, -10.0, 50.0, -20.0])
    years = [2021, 2021, 2022, 2022, 2023, 2023]
    a, b = report.evaluate(pnl, years, KILL), report.evaluate(pnl, years, KILL)
    assert a.expectancy_ci == b.expectancy_ci
    assert a.expectancy_ci[0] < a.expectancy < a.expectancy_ci[1]
    assert [(r.year, r.trades, r.net) for r in a.by_year] == [(2021, 2, 20.0), (2022, 2, 10.0), (2023, 2, 30.0)]
    assert a.pf == pytest.approx(100 / 40) and a.net == pytest.approx(60.0)
    assert a.max_drawdown == pytest.approx(20.0)      # 30, 20, 40, 30, 80, 60: the last fall is 20


# --- logged first --------------------------------------------------------------------------------------------------

BLOCK = """```screen
id: Z1
strategy: zed
purpose: screen
instruments: [MNQ]
data_version: 1
contracts: 1
kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
params_hash: abc123abc123
```"""

LOG = f"""# log

## Strategy funnel

### Z1 — a test idea — logged 2026-01-01, before testing
- Rules: none.

#### Z1 sub entry
text with a fenced block that has a heading-like line:
```
# not a heading
```

{BLOCK}

### Z2 — another idea
- nothing

## Later heading
"""


def _git(directory: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=directory, check=True,
                   capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "EXPERIMENT_LOG.md").write_text(LOG, encoding="utf-8", newline="")
    _git(tmp_path, "add", "EXPERIMENT_LOG.md")
    _git(tmp_path, "commit", "-q", "-m", "log")
    return tmp_path / "EXPERIMENT_LOG.md"


def test_a_committed_block_is_found_by_strategy_or_id_and_parsed(repo):
    for selector in ("zed", "Z1", "z1"):
        found = ideas.find(selector, repo)
        assert (found.id, found.strategy, found.instruments, found.kill) == ("Z1", "zed", ("MNQ",), KILL)
        ideas.check_committed(found, repo)
    with pytest.raises(ScreenRefused, match="no idea 'nope'"):
        ideas.find("nope", repo)


def test_an_edited_block_is_refused_until_it_is_committed(repo):
    repo.write_text(repo.read_text(encoding="utf-8").replace("min_pf: 1.15", "min_pf: 1.0"), encoding="utf-8")
    with pytest.raises(ScreenRefused, match="differs from the committed"):
        ideas.check_committed(ideas.find("zed", repo), repo)
    _git(repo.parent, "commit", "-q", "-am", "loosen")
    ideas.check_committed(ideas.find("zed", repo), repo)


def test_a_block_that_was_never_committed_is_refused(tmp_path):
    _git(tmp_path, "init", "-q")
    log = tmp_path / "EXPERIMENT_LOG.md"
    log.write_text("# log\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "empty")
    log.write_text(LOG, encoding="utf-8", newline="")
    with pytest.raises(ScreenRefused, match="not in the committed log"):
        ideas.check_committed(ideas.find("zed", log), log)


def test_a_log_outside_a_git_repo_is_refused(tmp_path):
    log = tmp_path / "EXPERIMENT_LOG.md"
    log.write_text(LOG, encoding="utf-8", newline="")
    with pytest.raises(ScreenRefused, match="cannot show that the idea was logged first"):
        ideas.check_committed(ideas.find("zed", log), log)


@pytest.mark.parametrize("edit, message", [
    ("strategy: zed", "strategy: zed\nsurprise: 1"),
    ("contracts: 1", "contracts: 2"),
    ("purpose: screen", "purpose: maybe"),
    ("instruments: [MNQ]", "instruments: []"),
    ("params_hash: abc123abc123\n", ""),
    ("id: Z1", "id: Z9"),
    ("kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}", "kill: {min_trades: 200}"),
])
def test_a_malformed_block_is_refused(tmp_path, edit, message):
    log = tmp_path / "EXPERIMENT_LOG.md"
    log.write_text(LOG.replace(edit, message), encoding="utf-8", newline="")
    with pytest.raises(ScreenRefused):
        ideas.find("zed" if "strategy: zed" in log.read_text(encoding="utf-8") else "Z1", log)


def test_two_blocks_in_one_entry_are_refused(tmp_path):
    log = tmp_path / "EXPERIMENT_LOG.md"
    log.write_text(LOG.replace("### Z2", BLOCK + "\n\n### Z2"), encoding="utf-8", newline="")
    with pytest.raises(ScreenRefused, match="exactly one"):
        ideas.find("zed", log)


class _Fake(registry.ScreenStrategy):
    id = "zed"
    code_files = ()

    def __init__(self, trades=None, hash_="abc123abc123"):
        self._trades, self._hash = trades or [], hash_

    def params(self):
        return {}

    def params_hash(self):
        return self._hash

    def trades(self, bars, instrument, data_version):
        return list(self._trades)


def _install(monkeypatch, fake: _Fake):
    monkeypatch.setitem(registry.REGISTRY, "zed", lambda: fake)


def test_the_screen_refuses_an_unlisted_instrument_a_changed_strategy_and_a_second_result(repo, monkeypatch):
    _install(monkeypatch, _Fake())
    with pytest.raises(ScreenRefused, match="not MES"):
        screen_run.require("zed", "MES", repo)
    _install(monkeypatch, _Fake(hash_="ffffffffffff"))
    with pytest.raises(ScreenRefused, match="changed since it was logged"):
        screen_run.require("zed", "MNQ", repo)
    _install(monkeypatch, _Fake())
    found, _ = screen_run.require("zed", "MNQ", repo)
    ideas.append_result(found, "MNQ", ideas.result_heading("Z1", "MNQ") + "2026-12-21\n- done", repo)
    with pytest.raises(ScreenRefused, match="already has a native screen result"):
        screen_run.require("zed", "MNQ", repo)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_result_is_inserted_at_the_end_of_the_entry_and_nothing_else_moves(tmp_path, newline):
    log = tmp_path / "EXPERIMENT_LOG.md"
    original = LOG.replace("\n", newline)
    log.write_text(original, encoding="utf-8", newline="")
    found = ideas.find("zed", log)
    heading = ideas.result_heading("Z1", "MNQ") + "2026-12-21"
    ideas.append_result(found, "MNQ", heading + "\n- a line\n", log)
    new = log.read_bytes().decode("utf-8")
    before, after = original.split("### Z2")
    assert new.startswith(before.rstrip())                       # everything before is untouched
    assert new.endswith(f"### Z2{after}")                        # and everything after
    inserted = new[len(before.rstrip()):-len(f"### Z2{after}")]
    assert heading in inserted and "- a line" in inserted
    assert ("\r\n" in new) == (newline == "\r\n") and (newline == "\r\n" or "\r" not in new)
    assert ideas.has_result(found, "MNQ", log) and not ideas.has_result(found, "MES", log)
    with pytest.raises(ScreenRefused):
        ideas.append_result(found, "MNQ", heading + "\n", log)


def test_a_run_records_the_result_in_the_log_and_the_trades_beside_it(repo, tmp_path, monkeypatch):
    def trade(day: int, pnl: float) -> Trade:
        ts = pd.Timestamp("2022-01-03 15:00", tz="UTC") + pd.Timedelta(days=day)
        return Trade("MNQ", Side.LONG, 1, ts, 100.0, ts + pd.Timedelta(hours=1), 101.0, FillType.TAKE_PROFIT, 1.3, pnl,
                     None, None, None, None, None)

    trades = [trade(i, 20.0 if i % 2 else -10.0) for i in range(10)]
    _install(monkeypatch, _Fake(trades))
    monkeypatch.setenv("PROPBT_EVAL_LAB_DIR", str(tmp_path / "lab"))
    monkeypatch.setattr(screen_run, "load_in_sample", lambda instrument, data_version: pd.DataFrame({"x": [1]}))
    lines: list[str] = []
    out = screen_run.run("zed", "MNQ", log_path=repo, log=lines.append, today=dt.date(2026, 12, 21))
    assert out["verdict"] == report.KILLED and any("10 trades" in r for r in out["reasons"])
    text = repo.read_text(encoding="utf-8")
    assert "#### Z1 native screen — MNQ — 2026-12-21" in text and "| 2022 | 10 |" in text
    assert text.index("#### Z1 native screen") < text.index("### Z2")
    saved = Path(out["path"])
    assert saved.parent == tmp_path / "lab" / "screens" and saved.exists()
    with pytest.raises(ScreenRefused, match="already has"):
        screen_run.run("zed", "MNQ", log_path=repo, log=lines.append)


def test_a_dry_run_changes_nothing(repo, tmp_path, monkeypatch):
    _install(monkeypatch, _Fake())
    before = repo.read_bytes()
    out = screen_run.run("zed", "MNQ", dry_run=True, log_path=repo, log=lambda _: None)
    assert out == {"id": "Z1", "dry_run": True} and repo.read_bytes() == before


def test_the_a1_screen_hash_covers_its_rule_and_ignores_the_instrument():
    a1 = registry.get("a1")
    assert a1.params_hash() == registry.get("a1").params_hash() and len(a1.params_hash()) == 12
    assert "symbol" not in a1.params() and a1.params()["flat_by"] == "15:55"
