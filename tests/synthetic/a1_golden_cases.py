"""A1's synthetic goldens: the cases and how each is run. Kept apart from the engine's synthetic set
(golden_cases.py), which is the session-open strategy and random flow. Nothing here is licensed data.
Re-record on purpose only: `python -m tests.fixtures.record_synthetic_golden_a1`.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

from propbt.config import load_prop_rules
from propbt.data.loader import load_ohlcv
from propbt.research.a1 import limits_off, run_a1
from propbt.strategy.opening_range import OpeningRangeConfig
from tests.engine_golden import _combine, _curve_digest, _fill, _trade

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_golden_a1"

# (config, True = judged by the Topstep rules / False = limits off, so the whole window trades)
CASES = {
    "mnq_2023_03_2r": (OpeningRangeConfig(symbol="MNQ", start="2023-02-27", end="2023-03-24"), False),
    "mes_2024_02_2r": (OpeningRangeConfig(symbol="MES", start="2024-01-29", end="2024-02-23"), False),
    "mnq_2025_03_1r_risk": (OpeningRangeConfig(
        symbol="MNQ", start="2025-03-03", end="2025-03-21", target_r=1.0, contracts=None, risk_dollars=400.0), True),
    "mes_2023_03_tv_timing": (OpeningRangeConfig(
        symbol="MES", start="2023-02-27", end="2023-03-24", window_start="09:50", window_end="11:35",
        flat_by="16:00"), False),
}


def run_case(name: str) -> dict:
    """Call with PROPBT_DATA_DIR on the synthetic market."""
    config, topstep = CASES[name]
    bars = load_ohlcv(config.symbol).loc[config.start: config.end]
    run = run_a1(bars, config, load_prop_rules() if topstep else limits_off(load_prop_rules()))
    return {
        "config": dataclasses.asdict(config),
        "fills": [_fill(f) for f in run.result.fills],
        "trades": [_trade(t) for t in run.trades],
        "rejections": [r.reason for r in run.result.rejections],
        "combine": _combine(run.result.combine),
        "equity_curve_n": len(run.result.equity_curve),
        "equity_curve_sha256": _curve_digest(run.result.equity_curve),
    }
