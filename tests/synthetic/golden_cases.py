"""The synthetic golden set: the cases, built from the SAME `Case` / `run_case` / serializers as the licensed
engine reference (tests/engine_golden.py, unchanged). Only the market differs: these windows are on the
synthetic bars (propbt/data/synthetic.py), so the recorded files hold nothing but results derived from
synthetic data and may be committed (the leak guard refuses OHLCV parquets, and none is written here).

Each random-flow case's seed was found by a probe over seeds 1-30 of its window so the case hits the engine path
it is named for; the notes say which. Re-record with `python -m tests.fixtures.record_synthetic_golden`.
"""
from __future__ import annotations

from pathlib import Path

from tests.engine_golden import Case

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_golden"

CASES = [
    Case("synth_mnq_news_2023_03", "MNQ", "2023-03-06", "2023-03-17", "yaml_news",
         note="real strategy.yaml legs incl. news on two synthetic weeks: SL, TP, same-bar exits, position_already_open, news legs"),
    Case("synth_mes_2024_02", "MES", "2024-02-05", "2024-02-16", "yaml",
         note="MES, session-open legs only; many rejections (position_already_open, after_close)"),
    Case("synth_mnq_rnd_dlock_mll", "MNQ", "2023-03-06", "2023-03-10", "random",
         random={"contracts": 5, "sl": 25.0, "tp": 25.0, "prob": 0.05, "seed": 1},
         note="daily-lock flatten, then a 16:10 close flatten, then MLL-breach flatten (Combine failed)"),
    Case("synth_mnq_rnd_dlock_incomplete", "MNQ", "2023-03-06", "2023-03-10", "random",
         random={"contracts": 5, "sl": 25.0, "tp": 25.0, "prob": 0.05, "seed": 2},
         note="daily locks that reset across days, 16:10 close flattens, Combine never resolves"),
    Case("synth_mes_rnd_pass", "MES", "2024-02-05", "2024-02-23", "random",
         random={"contracts": 5, "sl": 6.0, "tp": 30.0, "prob": 0.05, "seed": 13},
         note="target hit with consistency satisfied: Combine passed (across the 2024-02-19 closure)"),
    Case("synth_mes_rnd_consistency_held", "MES", "2024-02-05", "2024-02-23", "random",
         random={"contracts": 5, "sl": 8.0, "tp": 40.0, "prob": 0.03, "seed": 19},
         note="target hit but the best day is over 55% of profit: consistency held, stays incomplete"),
    Case("synth_mes_rnd_position_limit", "MES", "2024-02-05", "2024-02-07", "random",
         random={"contracts": 51, "sl": 6.0, "tp": 12.0, "prob": 0.05, "seed": 1},
         note="51 micros = 5.1 mini-equivalents, over the 5.0 cap: position_limit rejections, no fills"),
    Case("synth_mes_rnd_custom_intraday", "MES", "2024-02-05", "2024-02-09", "random",
         random={"contracts": 2, "sl": 4.0, "tp": 12.0, "prob": 0.08, "seed": 3}, prop="custom_intraday", bundle=False,
         note="intraday-trailing MLL, no daily limit, no consistency, no freeze"),
    Case("synth_mnq_combine_attempt_2023_03", "MNQ", "2023-03-07", "2023-03-07", "yaml_news",
         combine_attempt_from="2023-03-07", max_calendar_days=10, bundle=False,
         note="sim.combine.run_combine_attempt: warm-up days + trading_start_ts"),
]
CASES_BY_NAME = {c.name: c for c in CASES}
