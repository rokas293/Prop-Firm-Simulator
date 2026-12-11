"""G10 refactor gate: the engine must reproduce the reference recorded before
`run_backtest`'s bar loop became a reusable stepper -- fills, rejections, paired
trades, per-bar equity log, run-bundle files and Combine verdicts, with exact
float equality (no tolerance). See tests/engine_golden.py.

`test_historical_run_bundle_reproduces` additionally replays the full configured
backtest, under the convention and rules it was recorded with, and compares it
with a bundle written by the engine weeks earlier. It reads `runs/` (git-ignored,
so present only on the author's machine) and takes a couple of minutes, so it is
opt-in: PROPBT_SLOW=1.
"""
from __future__ import annotations

import dataclasses
import functools
import json
import os
from pathlib import Path

import pandas as pd
import pytest

from propbt.config import PROJECT_ROOT, load_prop_rules
from propbt.data import versions
from propbt.engine.convention import V1, V2
from tests.engine_golden import (
    CASES, FIXTURE_DIR, FIXTURE_DIR_DV2, FIXTURE_DIR_R1, FIXTURE_DIR_V1, R1_CASES, RULES_R1, V1_CASES,
    data_available, dumps, run_case, touches_a_roll,
)

HISTORICAL_BUNDLE = PROJECT_ROOT / "runs" / "20260802T180304Z_6b373299"


def _assert_frames_identical(expected: pd.DataFrame, actual: pd.DataFrame, what: str) -> None:
    try:
        pd.testing.assert_frame_equal(expected, actual, check_exact=True)
    except AssertionError as e:  # name the artifact, keep pandas' pointer to the first differing cell
        raise AssertionError(f"{what} differs from the recorded reference:\n{e}") from None


@pytest.mark.needs_data
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_engine_reproduces_recorded_reference(case):
    golden_path = FIXTURE_DIR / f"{case.name}.json"
    if not golden_path.exists():
        pytest.fail(f"missing recorded reference {golden_path} (tests/fixtures/record_engine_golden_g10.py)")
    if not data_available(case.symbol):
        pytest.skip(f"no {case.symbol} data file")

    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    out = run_case(case)

    # JSON round-trip so tuples/None/ints compare like the stored file does.
    summary = json.loads(dumps(out["summary"]))
    for key in ("fills", "rejections", "trades", "combine", "equity_curve_n", "equity_curve_sha256", "n_trading_days"):
        assert summary.get(key) == golden["summary"].get(key), f"{case.name}: {key} differs from reference"
    assert summary == golden["summary"]

    _assert_frames_identical(pd.read_parquet(FIXTURE_DIR / f"{case.name}.equity.parquet"), out["equity"], "equity")
    if out["trades"] is not None:
        _assert_frames_identical(pd.read_parquet(FIXTURE_DIR / f"{case.name}.trades.parquet"), out["trades"], "trades.parquet")
    assert out["stats"] == golden["stats"], f"{case.name}: stats.json differs from reference"
    assert out["meta"] == golden["meta"], f"{case.name}: meta.json differs from reference"


@pytest.mark.needs_data
@pytest.mark.parametrize("case", R1_CASES, ids=[c.name for c in R1_CASES])
def test_r1_rule_set_still_reproduces_the_r1_reference(case):
    """R2 changed the rules on purpose (reports/R2/, FIXTURE_DIR provenance). The R1 reference is kept: a
    session or Autopilot run stored under convention 2 carries R1's rule values and must rebuild to the same
    trades, so the engine under convention v2 and `prop_rules_r1.yaml` must keep reproducing it exactly."""
    if not data_available(case.symbol):
        pytest.skip(f"no {case.symbol} data file")
    golden = json.loads((FIXTURE_DIR_R1 / f"{case.name}.json").read_text(encoding="utf-8"))
    out = run_case(case, convention=V2, rules_file=RULES_R1)
    assert json.loads(dumps(out["summary"])) == golden["summary"]
    _assert_frames_identical(pd.read_parquet(FIXTURE_DIR_R1 / f"{case.name}.equity.parquet"), out["equity"], "equity (r1)")
    if out["trades"] is not None:
        _assert_frames_identical(pd.read_parquet(FIXTURE_DIR_R1 / f"{case.name}.trades.parquet"), out["trades"], "trades (r1)")
    assert out["stats"] == golden["stats"]
    assert out["meta"] == golden["meta"]


@pytest.mark.needs_data
@pytest.mark.parametrize("case", V1_CASES, ids=[c.name for c in V1_CASES])
def test_v1_convention_still_reproduces_the_pre_r1_reference(case):
    """R1: the legacy convention (close-marked, no holding rule) is frozen. A persisted Autopilot run
    recorded before R1 is rebuilt under it, so it must keep reproducing the reference recorded before
    R1 existed. The only differences allowed are the two additive R1 fields (the bundle's
    `equity_low` column and meta's `engine_convention`)."""
    if not data_available(case.symbol):
        pytest.skip(f"no {case.symbol} data file")
    golden = json.loads((FIXTURE_DIR_V1 / f"{case.name}.json").read_text(encoding="utf-8"))
    out = run_case(case, convention=V1, flat_by=None, rules_file=RULES_R1)
    assert json.loads(dumps(out["summary"])) == golden["summary"]
    expected_eq = pd.read_parquet(FIXTURE_DIR_V1 / f"{case.name}.equity.parquet")
    actual_eq = out["equity"]
    if "equity_low" in actual_eq.columns:
        assert actual_eq["equity_low"].isna().all()
        actual_eq = actual_eq.drop(columns=["equity_low"])
    _assert_frames_identical(expected_eq, actual_eq, "equity (v1)")
    if out["trades"] is not None:
        _assert_frames_identical(pd.read_parquet(FIXTURE_DIR_V1 / f"{case.name}.trades.parquet"), out["trades"], "trades (v1)")
    assert out["stats"] == golden["stats"]
    if out["meta"] is not None:
        assert out["meta"].pop("engine_convention") == 1
    assert out["meta"] == golden["meta"]


def _needs_v2(case) -> None:
    if not data_available(case.symbol) or not versions.v2_ready():
        pytest.skip(f"no {case.symbol} data version 2")


@pytest.mark.needs_data
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_data_version_2_changes_only_the_cases_a_roll_touches(case):
    """A case a roll does not touch must give the version 1 reference on version 2; one it does touch has its own."""
    _needs_v2(case)
    recorded = (FIXTURE_DIR_DV2 / f"{case.name}.json").exists()
    assert recorded == touches_a_roll(case), f"{case.name}: a version 2 reference exists exactly when a roll changes its bars"
    folder = FIXTURE_DIR_DV2 if recorded else FIXTURE_DIR
    golden = json.loads((folder / f"{case.name}.json").read_text(encoding="utf-8"))
    out = run_case(case, data_version=2)

    assert json.loads(dumps(out["summary"])) == golden["summary"]
    _assert_frames_identical(pd.read_parquet(folder / f"{case.name}.equity.parquet"), out["equity"], "equity (dv2)")
    if out["trades"] is not None:
        _assert_frames_identical(pd.read_parquet(folder / f"{case.name}.trades.parquet"), out["trades"], "trades (dv2)")
    assert out["stats"] == golden["stats"]
    if out["meta"] is not None:
        assert out["meta"].pop("data_version") == 2
        golden["meta"].pop("data_version", None)
    assert out["meta"] == golden["meta"]


def test_the_version_2_differences_start_at_the_roll():
    """The recorded differences are accounted for: before our switch both references trade identically."""
    names = sorted(p.stem for p in FIXTURE_DIR_DV2.glob("*.json"))
    assert names, "no data version 2 reference"
    for name in names:
        old, new = (json.loads((d / f"{name}.json").read_text(encoding="utf-8"))["summary"]
                    for d in (FIXTURE_DIR, FIXTURE_DIR_DV2))
        symbol = old["case"]["symbol"]
        first = pd.Timestamp(old["case"]["start"], tz="UTC")
        # the roll in (or just before) the case's window: a week's window can begin the day its contract changed
        switch = versions.roll_schedule(symbol, 2).next_after(first - pd.Timedelta(days=7)).open_at
        for key in ("fills", "rejections"):
            before = [[row for row in summary[key] if pd.Timestamp(row["ts"]) < switch] for summary in (old, new)]
            assert before[0] == before[1], f"{name}: {key} differ before the roll"


def test_reference_covers_the_engine_paths_the_refactor_could_break():
    """The cases are only a gate if, together, they hit every branch of the bar loop."""
    fills, rejections, statuses = [], [], set()
    n_same_bar = 0
    for case in CASES:
        golden = json.loads((FIXTURE_DIR / f"{case.name}.json").read_text(encoding="utf-8"))
        s = golden["summary"]
        fills += s["fills"]
        rejections += [r["reason"] for r in s["rejections"]]
        statuses.add((s["combine"]["status"], s["combine"]["fail_reason"], s["combine"]["target_hit"], s["combine"]["consistency_passed"]))
        for a, b in zip(s["fills"], s["fills"][1:]):
            if a["fill_type"] == "entry" and b["ts"] == a["ts"] and b["fill_type"] != "entry":
                n_same_bar += 1
    kinds = {f["fill_type"] for f in fills}
    assert {"entry", "stop_loss", "take_profit", "daily_lock_flatten", "mll_breach_flatten", "session_close_flatten"} <= kinds
    assert {"position_already_open", "position_limit"} <= set(rejections)
    assert n_same_bar > 0
    assert ("passed", None, True, True) in statuses
    assert ("failed", "mll_breach", False, None) in statuses
    assert ("incomplete", None, True, False) in statuses
    assert any(sym.startswith("news") for sym in {f["reason"].split(":")[0] for f in fills if f["reason"]})


@pytest.mark.needs_data
@pytest.mark.skipif(os.environ.get("PROPBT_SLOW") != "1", reason="opt-in: slow, set PROPBT_SLOW=1")
@pytest.mark.skipif(not HISTORICAL_BUNDLE.exists(), reason="opt-in: needs the historical run bundle (runs/ is git-ignored); only checked with PROPBT_SLOW=1")
def test_historical_run_bundle_reproduces(tmp_path, monkeypatch):
    import run as run_cli  # the same code path as `python run.py review`
    from propbt.reporting.run_bundle import write_run_bundle
    from propbt.sim.config import load_evaluate_config

    # The bundle predates R1, so replay it as V1_CASES are replayed: close-marked convention, no holding rule,
    # R1 rule values. `run.py review` itself always uses today's defaults.
    rules = dataclasses.replace(load_prop_rules(RULES_R1), no_overnight=False, close_time=None)
    monkeypatch.setattr(run_cli, "load_prop_rules", lambda: rules)
    monkeypatch.setattr(run_cli, "run_backtest", functools.partial(run_cli.run_backtest, convention=V1))

    config = str(PROJECT_ROOT / "propbt" / "config" / "strategy.yaml")
    cb = run_cli._run_configured_backtest(config)
    oos = load_evaluate_config(str(PROJECT_ROOT / "propbt" / "config" / "evaluate.yaml")).walk_forward.out_of_sample_start
    meta = write_run_bundle(
        cb.result, cb.trades, cb.sliced_df, cb.symbol, cb.sessions_cfg, cb.prop_cfg,
        config_path=config, run_cfg=cb.run_cfg, news_cfg=cb.news_cfg, is_oos_split_date=oos, runs_dir=str(tmp_path),
    )
    new = tmp_path / meta.run_id
    _assert_frames_identical(pd.read_parquet(HISTORICAL_BUNDLE / "trades.parquet"), pd.read_parquet(new / "trades.parquet"), "trades.parquet")
    equity = pd.read_parquet(new / "equity.parquet")
    if "equity_low" in equity.columns:   # R1's additive column; the legacy convention leaves it empty
        assert equity["equity_low"].isna().all()
        equity = equity.drop(columns=["equity_low"])
    _assert_frames_identical(pd.read_parquet(HISTORICAL_BUNDLE / "equity.parquet"), equity, "equity.parquet")
    assert json.loads((HISTORICAL_BUNDLE / "stats.json").read_text()) == json.loads((new / "stats.json").read_text())
    old_meta = json.loads((HISTORICAL_BUNDLE / "meta.json").read_text())
    new_meta = json.loads((new / "meta.json").read_text())
    for volatile in ("run_id", "created_at"):
        old_meta.pop(volatile), new_meta.pop(volatile)
    assert new_meta.pop("engine_convention") == 1
    assert old_meta == new_meta
