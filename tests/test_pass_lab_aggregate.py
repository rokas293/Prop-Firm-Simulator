"""From per-start outcomes to the results file: duplicates, benchmark, evidence, samples, end positions."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.research.pass_lab.aggregate import distinct_representatives, headline, summarize_config, summarize_instrument
from propbt.research.pass_lab.fastsim import (
    EV_DLL_LOCK, EV_STALE_EOD, STATUS_FAILED, STATUS_INCOMPLETE, STATUS_PASSED, arm_signals, first_per_bar, make_market,
)
from propbt.research.pass_lab.grid import PassLabConfig
from propbt.research.pass_lab.run_grid import run_config
from propbt.research.pass_lab.signals import bar_chunk, merge_chunks
from propbt.research.pass_lab.stats import block_weights
from tests.test_pass_lab_parity import walk

N = 120
STARTS = [dt.date(2023, 1, 2) + dt.timedelta(days=i) for i in range(N)]
WEIGHTS = {block: block_weights(N, block, resamples=200) for block in (60, 20, 120)}
# The trading-day list `end_pos` indexes: position p is day p + 1, and attempts end after the last start.
DAYS = [STARTS[0] - dt.timedelta(days=1), *STARTS, *(STARTS[-1] + dt.timedelta(days=i) for i in range(1, 61))]


def fake_arrays(a_rate: float, null_rate: float, seed: int = 0, joint: str = "x", runs: int = 5) -> dict:
    rng = np.random.default_rng(seed)
    status = np.full((runs, N), STATUS_FAILED, dtype=np.int8)
    status[0][rng.random(N) < a_rate] = STATUS_PASSED
    for r in range(1, runs):
        status[r][rng.random(N) < null_rate] = STATUS_PASSED
    end_pos = np.tile(np.arange(N, dtype=np.int16) + 4, (runs, 1))
    return {
        "status": status, "end_pos": end_pos, "n_entries": np.full((runs, N), 3, dtype=np.int16),
        "events": np.zeros((runs, N), dtype=np.int16), "balance": np.full((runs, N), 50000.0),
        "n_cap": np.zeros(runs, dtype=np.int64), "n_floor": np.zeros(runs, dtype=np.int64),
        "n_long": np.full(runs, 2, dtype=np.int64), "by_session": np.tile(np.array([0, 3 * N, 0, 0]), (runs, 1)),
        "joint": np.array(joint),
    }


def test_summary_rates_and_gap_by_hand():
    arrays = fake_arrays(0.0, 0.0)
    arrays["status"][0][:30] = STATUS_PASSED            # A: 25%
    arrays["status"][1:, :12] = STATUS_PASSED           # each null seed: 10%
    row = summarize_config(arrays, STARTS, WEIGHTS, DAYS)
    assert row["pass_rate"] == 0.25 and row["null_pass_rate"] == 0.10
    assert abs(row["gap"] - 0.15) < 1e-12
    assert row["accounts_per_pass"] == 4.0
    assert row["to_pass"]["median_days"] == 5.0         # end_pos = position + 4
    assert row["to_pass"]["median_trades"] == 3.0
    assert sum(row["days_to_pass_hist"]) == 30
    assert row["fail_split"]["passed"] == 0.25 and row["fail_split"]["mll"] == 0.75


def test_zero_passes_are_undefined_not_zero_or_infinite():
    row = summarize_config(fake_arrays(0.0, 0.0), STARTS, WEIGHTS, DAYS)
    assert row["accounts_per_pass"] is None
    assert row["to_pass"]["median_days"] is None
    assert row["sample_start"]["passed"] is None
    assert row["sample_start"]["failed"] is not None


def test_samples_are_the_median_duration_attempts():
    arrays = fake_arrays(0.0, 0.0)
    arrays["status"][0][[3, 7, 9]] = STATUS_PASSED
    arrays["end_pos"][0][3], arrays["end_pos"][0][7], arrays["end_pos"][0][9] = 3 + 1, 7 + 9, 9 + 19
    row = summarize_config(arrays, STARTS, WEIGHTS, DAYS)
    assert row["sample_start"]["passed"] == STARTS[7].isoformat()


def test_touches_count_every_run_of_a_config():
    arrays = fake_arrays(0.1, 0.1)
    arrays["events"][0][:2] = EV_STALE_EOD
    arrays["events"][3][:1] = EV_STALE_EOD | EV_DLL_LOCK
    row = summarize_config(arrays, STARTS, WEIGHTS, DAYS)
    assert row["_touches"]["stale_eod"] == 3
    assert row["_touches"]["attempts"] == 5 * N


def test_distinct_keeps_the_first_in_grid_order():
    reps, sizes, distinct = distinct_representatives(["a", "b", "a", "c", "b"])
    assert reps == [0, 1, 0, 3, 1]
    assert sizes == [2, 2, 2, 1, 2]
    assert distinct == [0, 1, 3]


def _full_key_grid():
    """Every risk and target, so the neighbour lookup has all it needs."""
    return [PassLabConfig(r, t, 1, None, True, 0.55, "first_signal") for r in (250, 500, 750, 1000, 1500) for t in (1.0, 1.5, 2.0, 3.0)]


def test_duplicates_are_collapsed_in_the_ranking_and_counted():
    configs = _full_key_grid()
    rows = [summarize_config(fake_arrays(0.1, 0.1, seed=i, joint=str(i)), STARTS, WEIGHTS, DAYS) for i in range(len(configs))]
    rows[5] = summarize_config(fake_arrays(0.1, 0.1, seed=0, joint="0"), STARTS, WEIGHTS, DAYS)     # the same as config 0
    data = summarize_instrument("MNQ", configs, rows)
    assert data["n_nominal"] == 20 and data["n_distinct"] == 19
    assert data["configs"][5]["duplicate_of"] == configs[0].id
    assert data["configs"][0]["duplicates"] == 2
    assert configs[5].id not in [t["id"] for t in data["top10"]]
    assert all(len(t["neighbours"]) >= 2 for t in data["top10"])


def test_a_strategy_equal_to_the_null_has_no_evidence_and_the_headline_says_so():
    configs = _full_key_grid()
    rows = [summarize_config(fake_arrays(0.2, 0.2, seed=i, joint=str(i)), STARTS, WEIGHTS, DAYS) for i in range(len(configs))]
    for row in rows:
        row["gap_ci"]["L60"] = (-0.1, 0.1)
    data = summarize_instrument("MES", configs, rows)
    assert data["evidence_ids"] == []
    assert headline({"MES": data}).startswith("No in-sample evidence")


def test_evidence_needs_the_gap_above_every_benchmark_value():
    configs = _full_key_grid()
    rows = [summarize_config(fake_arrays(0.2, 0.2, seed=i, joint=str(i)), STARTS, WEIGHTS, DAYS) for i in range(len(configs))]
    rows[3]["gap"], rows[3]["gap_ci"]["L60"] = 0.9, (0.5, 1.0)
    data = summarize_instrument("MNQ", configs, rows)
    assert data["evidence_ids"] == [configs[3].id]
    assert data["largest_gap_id"] == configs[3].id
    assert "one instrument only" in headline({"MNQ": data, "MES": {"evidence_ids": []}})


def test_run_config_end_positions_and_rows_on_a_small_market():
    sessions = load_sessions()
    df = walk("2024-03-04 00:00:00", 10, 3, scale=2.0)
    first_day = dt.date(2024, 3, 5)
    start = session_anchor_utc(first_day, "globex_reopen", sessions)
    rng = np.random.default_rng(0)
    chunk = bar_chunk(df, start, df.index[-1] + pd.Timedelta(minutes=1), sessions)
    picks = np.sort(rng.choice(len(chunk["ts_ns"]), 120, replace=False))
    chunk.update(sig_ts_ns=chunk["ts_ns"][picks], sig_leg=np.zeros(120, dtype=np.int8),
                 sig_side=rng.choice([-1, 1], 120).astype(np.int8), sig_sl=np.full(120, 10.0))
    bars, signals = merge_chunks([chunk], load_prop_rules())
    market = make_market(bars)
    first = first_per_bar(signals)
    by_arm = {"first_signal": arm_signals(first, market.session, "first_signal"), "ny_only": arm_signals(first, market.session, "ny_only")}
    ordinals = np.unique(bars["wall_day"])
    days = [dt.date.fromordinal(int(d)) for d in ordinals]
    starts = days[1:3]
    first_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(d, "globex_reopen", sessions).value) for d in starts])
    end_bars = np.full(2, len(market.ts_ns))
    config = PassLabConfig(1500, 1.0, 2, None, False, 0.55, "first_signal")
    out = run_config(market, bars["wall_day"], by_arm, config, load_contracts()["MNQ"], load_prop_rules(), 1, first_bars, end_bars, ordinals)
    assert out["status"].shape == (21, 2)
    resolved = out["status"] != STATUS_INCOMPLETE
    assert resolved.any()
    # A resolved attempt's end position is its last day's index minus 1 (position p = trading day p + 1).
    assert (out["end_pos"][resolved] >= 0).all()
    assert (out["end_pos"][resolved] <= len(days) - 2).all()
    assert str(out["joint"]) != ""
