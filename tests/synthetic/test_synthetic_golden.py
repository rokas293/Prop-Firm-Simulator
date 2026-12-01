"""The synthetic golden set: the engine must reproduce, exactly, its recorded results on the synthetic market.

Same comparison as tests/test_engine_golden_g10.py (fills, rejections, paired trades, per-bar equity log, run-bundle
files, Combine verdicts; `==` on floats, no tolerance), on bars that CI can generate: the licensed goldens
(tests/fixtures/engine_golden_g10*) stay real-data-only and untouched. A failure here after an engine change means
the engine's behaviour changed; after a generator change the fingerprint test in test_generator.py fails first.
`meta.config_hash` is the sha256 of strategy.yaml's bytes, so editing that file fails the yaml cases by design.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from tests.engine_golden import dumps, run_case
from tests.synthetic.golden_cases import CASES, FIXTURE_DIR

pytestmark = pytest.mark.synthetic


def _identical(expected: pd.DataFrame, actual: pd.DataFrame, what: str) -> None:
    try:
        pd.testing.assert_frame_equal(expected, actual, check_exact=True)
    except AssertionError as e:
        raise AssertionError(f"{what} differs from the recorded reference:\n{e}") from None


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_engine_reproduces_the_synthetic_reference(synthetic_env, case):
    golden_path = FIXTURE_DIR / f"{case.name}.json"
    assert golden_path.exists(), f"missing {golden_path}: python -m tests.fixtures.record_synthetic_golden"
    golden = json.loads(golden_path.read_text(encoding="utf-8"))
    out = run_case(case)

    summary = json.loads(dumps(out["summary"]))
    for key in ("fills", "rejections", "trades", "combine", "equity_curve_n", "equity_curve_sha256", "n_trading_days"):
        assert summary.get(key) == golden["summary"].get(key), f"{case.name}: {key} differs from reference"
    assert summary == golden["summary"]
    _identical(pd.read_parquet(FIXTURE_DIR / f"{case.name}.equity.parquet"), out["equity"], "equity")
    if out["trades"] is not None:
        _identical(pd.read_parquet(FIXTURE_DIR / f"{case.name}.trades.parquet"), out["trades"], "trades.parquet")
    assert out["stats"] == golden["stats"], f"{case.name}: stats.json differs from reference"
    assert out["meta"] == golden["meta"], f"{case.name}: meta.json differs from reference"


def test_the_set_holds_no_market_bars():
    """The leak guard's rule, checked here too: nothing recorded carries open/high/low/close/volume columns."""
    for path in FIXTURE_DIR.glob("*.parquet"):
        cols = {c.lower() for c in pd.read_parquet(path).columns}
        assert not {"open", "high", "low", "close", "volume"} <= cols, path.name


def test_the_synthetic_market_triggers_every_rule():
    """The cases are only a gate if, together, they make every rule of the account fire: the Combine's loss limits,
    the 16:10 ET holding rule, the position cap, the consistency rule, a pass, and every strategy leg."""
    fills, rejections, statuses = [], [], set()
    n_same_bar = 0
    daily_locks = 0
    for case in CASES:
        s = json.loads((FIXTURE_DIR / f"{case.name}.json").read_text(encoding="utf-8"))["summary"]
        fills += s["fills"]
        rejections += [r["reason"] for r in s["rejections"]]
        c = s["combine"]
        statuses.add((c["status"], c["fail_reason"], c["target_hit"], c["consistency_passed"]))
        daily_locks += sum(d["daily_loss_locked"] for d in c["day_logs"])
        for a, b in zip(s["fills"], s["fills"][1:]):
            if a["fill_type"] == "entry" and b["ts"] == a["ts"] and b["fill_type"] != "entry":
                n_same_bar += 1
    kinds = {f["fill_type"] for f in fills}
    assert {"entry", "stop_loss", "take_profit", "daily_lock_flatten", "mll_breach_flatten", "session_close_flatten"} <= kinds
    assert {"position_already_open", "position_limit", "after_close"} <= set(rejections)
    assert n_same_bar > 0 and daily_locks >= 2
    assert ("passed", None, True, True) in statuses                      # target + consistency
    assert ("failed", "mll_breach", False, None) in statuses             # max loss limit
    assert ("incomplete", None, True, False) in statuses                 # target hit, consistency (55%) held
    legs = {f["reason"].split(":")[0] for f in fills if f["reason"]}
    assert {"continuation", "mean_reversion", "news_continuation"} <= legs
