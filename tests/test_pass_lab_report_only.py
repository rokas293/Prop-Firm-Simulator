"""Amendment 2's report-only runs: placebos, gross R, cost stress, billing and max-T, plus the freeze that holds them."""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.engine.convention import V3
from propbt.engine.events import FillType
from propbt.engine.restrictions import restrictions_for
from propbt.research.pass_lab import freeze, run_signals
from propbt.research.pass_lab.aggregate import headline, pooled_summary, summarize_config, summarize_instrument, summarize_stress
from propbt.research.pass_lab.cache import load_merged, merged_path
from propbt.research.pass_lab.fastsim import (
    STATUS_FAILED, STATUS_PASSED, arm_signals, first_per_bar, make_market, make_terms, run_signals as size_signals, simulate,
)
from propbt.research.pass_lab.grid import PARITY_CASES, ParityCase, PassLabConfig, max_micros, rules_for
from propbt.research.pass_lab.guard import attempt_start_dates, attempt_window_end, load_in_sample, trading_days
from propbt.research.pass_lab.parity import differences, engine_outcome, fast_outcomes
from propbt.research.pass_lab.policy import PassLabPolicy, build_policy
from propbt.research.pass_lab.report_only import (
    ANTI_A_ROW, HEADLINE_NOT_ABOVE, LABEL_ABOVE, LABEL_NOT_ABOVE, ROTATION_SHIFTS, gross_r_summary, placebo_arms, placebo_fields,
    placebo_summary, rotated_sides, run_placebos, signal_classes, signal_trades, stressed_rules, taken_mask,
)
from propbt.research.pass_lab.run_grid import run_config, signal_days
from propbt.research.pass_lab.run_parity import STRESS_CASES, STRESS_REQUIRED_FILLS, missing_fills, stress_starts, stress_verdict
from propbt.research.pass_lab.signals import bar_chunk, merge_chunks
from propbt.research.pass_lab.stats import billing_periods, max_t_summary, periods_per_pass, studentized_gaps
from propbt.sim.combine import run_combine_attempt
from tests.test_pass_lab_parity import Scripted, build_rows, cached, early_close_keep, flat_market, walk, _rows_at, _set

RULES = load_prop_rules()
SESSIONS = load_sessions()
CONTRACTS = load_contracts()
HOLDING = restrictions_for(RULES).holding
FIRST_DAY = dt.date(2024, 3, 5)
_SMALL = {}


def small_market():
    """A noisy week and a half with signals from both legs in every session, cached like the real thing."""
    if not _SMALL:
        df = walk("2024-03-04 00:00:00", 10, 3, scale=2.0)
        rng = np.random.default_rng(0)
        chunk = bar_chunk(df, session_anchor_utc(FIRST_DAY, "globex_reopen", SESSIONS), df.index[-1] + pd.Timedelta(minutes=1), SESSIONS)
        picks = np.sort(rng.choice(len(chunk["ts_ns"]), 400, replace=False))
        chunk.update(sig_ts_ns=chunk["ts_ns"][picks], sig_leg=rng.integers(0, 2, 400).astype(np.int8),
                     sig_side=rng.choice([-1, 1], 400).astype(np.int8), sig_sl=np.full(400, 10.0))
        bars, signals = merge_chunks([chunk], RULES)
        _SMALL.update(market=make_market(bars), bars=bars, signals=signals)
    return _SMALL["market"], _SMALL["bars"], _SMALL["signals"]


# ---- item 1: rotation -------------------------------------------------------------------------------------------

def test_the_shifts_are_the_pre_registered_list():
    assert ROTATION_SHIFTS == (60, 98, 136, 174, 211, 249, 287, 325, 363, 401, 438, 476, 514, 552, 590, 628, 665, 703, 741, 779)
    assert min(ROTATION_SHIFTS) >= 60 and 839 - max(ROTATION_SHIFTS) >= 60
    assert len({s % 5 for s in ROTATION_SHIFTS}) > 1


def _class_fixture():
    leg = np.array([0, 1, 0, 1, 0, 0, 1, 0], dtype=np.int8)
    bar_i = np.arange(8)
    side = np.array([1, -1, -1, -1, 1, -1, 1, 1], dtype=np.int8)
    session = np.array([1, 1, 1, 1, 3, 3, 3, 3])      # classes: (0, asia) 0, 2; (1, asia) 1, 3; (0, ny) 4, 5, 7; (1, ny) 6
    return {"leg": leg, "bar_i": bar_i, "side": side}, session


def test_a_rotation_by_hand():
    signals, session = _class_fixture()
    # Shifting one day: the days hold positions 0-1, 2-3, then the rest. So (0, asia) moves on 1, (1, asia) on 1,
    # and neither NY class has a signal in the first day.
    day_i = np.array([0, 0, 1, 1, 2, 2, 2, 3])
    out = rotated_sides(signals, session, day_i, 1)
    assert out.tolist() == [-1, -1, 1, -1, 1, -1, 1, 1]


def test_a_signal_only_inherits_from_its_own_class_and_each_class_keeps_its_long_fraction():
    market, bars, signals = small_market()
    first = first_per_bar(signals)
    day_i = signal_days(bars, first, np.unique(bars["wall_day"]))
    classes = signal_classes(first, market.session)
    assert len(np.unique(classes)) >= 4
    for shift in (1, 3, 5):
        out = rotated_sides(first, market.session, day_i, shift)
        assert out.dtype == first["side"].dtype
        for cls in np.unique(classes):
            members = classes == cls
            assert sorted(out[members].tolist()) == sorted(first["side"][members].tolist())
    assert rotated_sides(first, market.session, day_i, 0).tolist() == first["side"].tolist()


def test_the_rotated_order_is_a_cycle_of_the_original_within_a_class():
    market, bars, signals = small_market()
    first = first_per_bar(signals)
    day_i = signal_days(bars, first, np.unique(bars["wall_day"]))
    classes = signal_classes(first, market.session)
    cls = np.unique(classes)[0]
    members = np.flatnonzero(classes == cls)
    offset = int((day_i[members] < 4).sum())
    out = rotated_sides(first, market.session, day_i, 4)[members]
    assert out.tolist() == np.roll(first["side"][members], -offset).tolist()


def test_both_arms_share_the_rotated_directions_and_only_side_changes():
    market, bars, signals = small_market()
    first = first_per_bar(signals)
    day_i = signal_days(bars, first, np.unique(bars["wall_day"]))
    arms = placebo_arms(first, market, day_i)
    assert len(arms) == 21
    for by_arm in arms:
        ny, every = by_arm["ny_only"], by_arm["first_signal"]
        assert np.isin(ny["ts_ns"], every["ts_ns"]).all()
        lookup = dict(zip(every["ts_ns"].tolist(), every["side"].tolist()))
        assert ny["side"].tolist() == [lookup[t] for t in ny["ts_ns"].tolist()]
        for name in ("bar_i", "sl_points", "ts_ns", "leg"):
            assert (every[name] == first[name]).all()


def test_anti_a_is_every_direction_flipped():
    market, bars, signals = small_market()
    first = first_per_bar(signals)
    arms = placebo_arms(first, market, signal_days(bars, first, np.unique(bars["wall_day"])))
    assert (arms[ANTI_A_ROW]["first_signal"]["side"] == -first["side"]).all()


def _base_arrays(market, bars, signals, first_bars, end_bars, ordinals, config):
    first = first_per_bar(signals)
    by_arm = {arm: arm_signals(first, market.session, arm) for arm in ("first_signal", "ny_only")}
    return run_config(market, bars["wall_day"], by_arm, config, CONTRACTS["MNQ"], RULES, 1, first_bars, end_bars, ordinals)


def test_placebo_runs_leave_the_original_21_runs_identical():
    market, bars, signals = small_market()
    ordinals = np.unique(bars["wall_day"])
    starts = [dt.date.fromordinal(int(d)) for d in ordinals][1:4]
    first_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(d, "globex_reopen", SESSIONS).value) for d in starts])
    end_bars = np.full(len(starts), len(market.ts_ns))
    config = PassLabConfig(1000, 1.0, 2, None, True, 0.55, "first_signal")
    before = _base_arrays(market, bars, signals, first_bars, end_bars, ordinals, config)
    first = first_per_bar(signals)
    arms = placebo_arms(first, market, signal_days(bars, first, ordinals))
    status = run_placebos(market, arms, config, CONTRACTS["MNQ"], RULES, 1, first_bars, end_bars)
    after = _base_arrays(market, bars, signals, first_bars, end_bars, ordinals, config)
    assert status.shape == (21, 3)
    assert set(before) == set(after)
    for name in before:
        assert np.array_equal(before[name], after[name]), name


def test_a_placebo_run_matches_the_simulator_given_the_same_directions_directly():
    market, bars, signals = small_market()
    ordinals = np.unique(bars["wall_day"])
    first = first_per_bar(signals)
    arms = placebo_arms(first, market, signal_days(bars, first, ordinals))
    first_bars, end_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(FIRST_DAY, "globex_reopen", SESSIONS).value)]), np.array([len(market.ts_ns)])
    config = PassLabConfig(500, 2.0, 2, None, False, 0.55, "ny_only")
    status = run_placebos(market, arms, config, CONTRACTS["MNQ"], RULES, 1, first_bars, end_bars)
    direct = simulate(market, size_signals(arms[4]["ny_only"], config, CONTRACTS["MNQ"], max_micros(rules_for(config, RULES)), None),
                      make_terms(config, RULES, CONTRACTS["MNQ"], 1), first_bars, end_bars)["status"]
    assert status[4][0] == direct[0]


def _rows(seed_offset=0, runs=5):
    from tests.test_pass_lab_aggregate import DAYS, STARTS, WEIGHTS, fake_arrays
    configs = [PassLabConfig(r, t, 1, None, True, 0.55, "first_signal") for r in (250, 500, 750, 1000, 1500) for t in (1.0, 1.5, 2.0, 3.0)]
    rows = [summarize_config(fake_arrays(0.2, 0.2, seed=i + seed_offset, joint=str(i), runs=runs), STARTS, WEIGHTS, DAYS) for i in range(len(configs))]
    return configs, rows


def test_placebo_rows_change_no_distinct_set_benchmark_evidence_or_ranking():
    from tests.test_pass_lab_aggregate import N
    configs, plain = _rows()
    _, with_placebo = _rows()
    rng = np.random.default_rng(1)
    for row in with_placebo:
        # A placebo so strong it would dominate anything it could reach.
        status = np.where(rng.random((ANTI_A_ROW + 1, N)) < 0.95, STATUS_PASSED, STATUS_FAILED).astype(np.int8)
        row.update(placebo_fields(status, row["null_pass_rate"]))
    a, b = summarize_instrument("MNQ", configs, plain), summarize_instrument("MNQ", configs, with_placebo)
    for name in ("n_distinct", "benchmark", "largest_gap", "largest_gap_id", "evidence_ids", "_distinct"):
        assert a[name] == b[name], name
    assert [t["id"] for t in a["top10"]] == [t["id"] for t in b["top10"]]
    assert [r["evidence"] for r in a["configs"]] == [r["evidence"] for r in b["configs"]]
    assert a["placebo"] is None and b["placebo"]["above_rotations"] is False


@pytest.mark.parametrize("a_gap, above", [(0.21, True), (0.20, False), (0.10, False)])
def test_the_label_needs_a_strictly_above_every_rotation(a_gap, above):
    rotation = np.array([[0.20] + [0.05] * 19, [0.01] * 20])
    summary = placebo_summary(a_gap, rotation, np.array([0.0, 0.0]))
    assert summary["above_rotations"] is above
    assert summary["label"] == (LABEL_ABOVE if above else LABEL_NOT_ABOVE)
    assert len(summary["rotation_values"]) == 20


def test_anti_a_is_outside_the_label_however_large_it_is():
    summary = placebo_summary(0.10, np.full((2, 20), 0.01), np.array([0.90, 0.0]))
    assert summary["above_rotations"] is True and summary["anti_a_largest"] == 0.90
    assert summary["a_rank"] == 1


def _qualifying_data(above: bool):
    configs, rows = _rows()
    from tests.test_pass_lab_aggregate import N
    for row in rows:
        row.update(placebo_fields(np.full((ANTI_A_ROW + 1, N), STATUS_FAILED, dtype=np.int8), row["null_pass_rate"]))
    rows[3]["gap"], rows[3]["gap_ci"]["L60"] = 0.9, (0.5, 1.0)
    for row in rows:
        if not above:
            row["_rotation_gaps"] = [0.95] * 20
    return summarize_instrument("MNQ", configs, rows)


@pytest.mark.parametrize("above", [True, False])
def test_the_headline_appends_the_fixed_words_only_when_evidence_sits_under_the_placebos(above):
    data = _qualifying_data(above)
    assert data["evidence_ids"]
    text = headline({"MNQ": data, "MES": {"evidence_ids": []}})
    assert (HEADLINE_NOT_ABOVE in text) is (not above)
    assert "one instrument only" in text and text.startswith("In-sample evidence")


def test_oos_needs_evidence_and_with_none_no_top_3_is_named():
    configs, rows = _rows()
    data = summarize_instrument("MNQ", configs, rows)
    assert data["evidence_ids"] == []
    pooled = pooled_summary({"MNQ": data})
    assert pooled["oos_eligible"] is False and pooled["top3"] == []
    assert headline({"MNQ": data}).startswith("No in-sample evidence")


def test_with_evidence_the_top_3_ranks_by_gap_and_says_which_met_the_rule():
    data = _qualifying_data(True)
    pooled = pooled_summary({"MNQ": data})
    assert pooled["oos_eligible"] is True and len(pooled["top3"]) == 3
    assert pooled["top3"][0]["evidence"] is True
    assert [t["gap"] for t in pooled["top3"]] == sorted((t["gap"] for t in pooled["top3"]), reverse=True)
    assert any(t["evidence"] is False for t in pooled["top3"])     # ranked by gap: a named config need not meet the rule


# ---- item 2: gross R --------------------------------------------------------------------------------------------

def _one_trade(df, rows, start, target):
    market, signals = cached(df, start, rows)
    first = first_per_bar(signals)
    r, exits = signal_trades(market, first, target)
    return market, first, r, exits


def test_gross_r_by_hand_stop_target_flat_and_the_same_bar_tie():
    df = flat_market("2023-03-06 18:00", "2023-03-08 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, "2023-03-07 09:05", high=15030.5)                                   # long reaches 3R from 15000
    _set(df, "2023-03-07 10:05", low=14989.5)                                    # long stopped
    _set(df, "2023-03-07 11:01", high=15030.5, low=14989.5)                      # both, on the entry bar: the stop wins
    _set(df, "2023-03-07 16:09", close=15005.0, high=15005.25)                   # flat at the close
    rows = _rows_at(("2023-03-07 09:00", 1), ("2023-03-07 10:00", 1), ("2023-03-07 11:00", 1), ("2023-03-07 15:00", 1))
    _, _, r, exits = _one_trade(df, rows, dt.date(2023, 3, 7), 3.0)
    assert r[:, 0].tolist() == [3.0, -1.0, -1.0, 0.5]
    assert (exits >= 0).all()


def test_a_short_is_the_mirror_of_a_long_on_the_same_signal():
    df = flat_market("2023-03-06 18:00", "2023-03-08 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, "2023-03-07 16:09", close=15005.0, high=15005.25)
    _, _, r, _ = _one_trade(df, _rows_at(("2023-03-07 15:00", 1)), dt.date(2023, 3, 7), 3.0)
    assert r[0, 1] == -r[0, 0] == -0.5


def test_a_signal_on_the_exit_bar_is_free_and_one_during_a_trade_is_dropped():
    df = flat_market("2023-03-06 18:00", "2023-03-08 12:00")
    df = df.astype({"open": float, "high": float, "low": float, "close": float})
    _set(df, "2023-03-07 09:05", high=15030.5)
    rows = _rows_at(("2023-03-07 09:00", 1), ("2023-03-07 09:03", 1), ("2023-03-07 09:05", 1))
    market, first, _, exits = _one_trade(df, rows, dt.date(2023, 3, 7), 3.0)
    assert taken_mask(first, np.ones(3, dtype=np.int8), exits).tolist() == [True, False, True]


def _engine_trades(window, symbol, factory, rules, start):
    """(entry price, exit price, side) per trade, from the real engine's fills."""
    attempt = run_combine_attempt(window, symbol, factory, CONTRACTS, rules, SESSIONS, start_date=start, slippage_ticks=0, convention=V3)
    assert attempt.combine.status == "incomplete", "the account rules ended the attempt, so the comparison is void"
    trades, entry = [], None
    for fill in attempt.fills:
        if fill.fill_type == FillType.ENTRY:
            entry = fill
        else:
            trades.append((entry.price, fill.price, entry.side.sign))
    return trades


def _no_account_rules():
    """Account rules that cannot end an attempt, no daily loss limit, no cost: what the gross test assumes."""
    return dataclasses.replace(
        RULES, commissions={k: 0.0 for k in RULES.commissions}, profit_target=1e12, mll_initial_offset=1e12,
        mll_freeze_trigger_balance=None, mll_freeze_floor=None, daily_loss_limit=None,
    )


def _compare_with_engine(market, first, trades, target):
    r, exits = signal_trades(market, first, target)
    used = taken_mask(first, first["side"], exits)
    columns = np.where(first["side"] > 0, 0, 1)
    assert int(used.sum()) == len(trades)
    assert len(trades) > 0
    for s, (entry, exit_price, sign) in zip(np.flatnonzero(used), trades):
        assert sign == first["side"][s]
        assert entry == market.open[first["bar_i"][s] + 1]
        assert r[s, columns[s]] == pytest.approx(sign * (exit_price - entry) / first["sl_points"][s], abs=1e-9)


@pytest.mark.parametrize("target", [1.0, 3.0])
@pytest.mark.parametrize("seed", [1, 2])
def test_the_gross_loop_matches_the_real_engine_at_zero_cost_on_synthetic_markets(seed, target):
    df = walk("2023-10-30 00:00:00", 12, seed, scale=1.2, keep=early_close_keep("2023-11-03"))
    rows = build_rows(df, seed)
    start = dt.date(2023, 10, 31)
    market, signals = cached(df, start, rows)
    first = first_per_bar(signals)
    config = PassLabConfig(1, target, 10 ** 6, None, False, 0.55, "first_signal")
    rules = _no_account_rules()

    def factory():
        return PassLabPolicy(Scripted(rows, "MNQ"), config, CONTRACTS["MNQ"].point_value, 50, HOLDING)

    _compare_with_engine(market, first, _engine_trades(df, "MNQ", factory, rules, start), target)


@pytest.mark.needs_data
@pytest.mark.skipif(not merged_path("MNQ", "bars").exists(), reason="the E2 signal cache has not been recorded")
@pytest.mark.parametrize("symbol", ["MNQ", "MES"])
def test_the_gross_loop_matches_the_real_engine_with_real_legs_on_a_short_window(symbol):
    df = load_in_sample(symbol)
    days = trading_days(df, SESSIONS)
    start = attempt_start_dates(days)[300]
    end = attempt_window_end(days, start, SESSIONS, 3)
    bars, signals = load_merged(symbol)
    market = make_market(bars)
    first_bar = int(np.searchsorted(market.ts_ns, session_anchor_utc(start, "globex_reopen", SESSIONS).value))
    end_bar = int(np.searchsorted(market.ts_ns, end.value))
    first = first_per_bar(signals)
    keep = (first["bar_i"] >= first_bar) & (first["bar_i"] < end_bar)
    window_signals = {name: values[keep] for name, values in first.items()}
    config = PassLabConfig(1, 2.0, 10 ** 6, None, False, 0.55, "first_signal")
    rules = _no_account_rules()

    def factory():
        return build_policy(config, symbol, "A", CONTRACTS, rules, SESSIONS, None)

    trades = _engine_trades(df.loc[df.index < end], symbol, factory, rules, start)
    _compare_with_engine(market, window_signals, trades, 2.0)


def _gross_rows(blocks=(2, 1), resamples=50, seeds=(0, 1, 2)):
    market, bars, signals = small_market()
    return gross_r_summary(market, bars["wall_day"], first_per_bar(signals), np.unique(bars["wall_day"]), seeds=seeds, blocks=blocks, resamples=resamples)


def test_the_gross_table_has_each_signal_set_at_each_target_and_is_valid_json():
    rows = _gross_rows()
    assert [(r["signal_set"], r["target_r"]) for r in rows] == [(s, t) for s in ("all", "ny") for t in (1.0, 1.5, 2.0, 3.0)]
    assert json.loads(json.dumps(rows, allow_nan=False)) == rows
    for row in rows:
        for version in ("per_signal", "per_trade"):
            part = row[version]
            assert part["diff"] == pytest.approx(part["a_mean_r"] - part["null_mean_r"])
            assert set(part["ci"]) == {"L2", "L1"}
            assert part["seed_mean_range"][0] <= part["null_mean_r"] <= part["seed_mean_range"][1]
        assert row["per_trade"]["n_a"] <= row["per_signal"]["n_a"]


def test_per_signal_counts_every_filled_signal_and_is_paired_on_it():
    rows = _gross_rows()
    market, bars, signals = small_market()
    first = first_per_bar(signals)
    _, exits = signal_trades(market, first, 1.0)
    assert rows[0]["per_signal"]["n_a"] == int((exits[:, 0] >= 0).sum())
    assert rows[0]["per_signal"]["n_a"] == rows[0]["per_signal"]["n_null_mean"]     # the same signals, for A and every seed


def test_a_null_equal_to_the_strategy_has_no_difference():
    market, bars, signals = small_market()
    first = first_per_bar(signals)
    from propbt.research.pass_lab.fastsim import null_sides
    same = {**first, "side": null_sides(7, first["ts_ns"])}
    rows = gross_r_summary(market, bars["wall_day"], same, np.unique(bars["wall_day"]), seeds=(7,), blocks=(2,), resamples=50)
    for row in rows:
        assert row["per_signal"]["diff"] == 0.0 and row["per_trade"]["diff"] == 0.0
        assert row["per_signal"]["ci"]["L2"] == [0.0, 0.0]


# ---- item 3: stress and billing ----------------------------------------------------------------------------------

def test_stressed_terms_are_the_pre_registered_ones_and_leave_the_base_alone():
    stressed = stressed_rules(RULES)
    assert stressed.commissions["MNQ"] == pytest.approx(1.80) and stressed.commissions["MES"] == pytest.approx(1.80)
    assert RULES.commissions["MNQ"] == pytest.approx(1.30)
    terms = make_terms(PassLabConfig(500, 1.0, 1, None, True, 0.55, "first_signal"), stressed, CONTRACTS["MNQ"], 2)
    assert terms.slip_points == pytest.approx(0.5) and terms.commission == pytest.approx(1.80)


@pytest.mark.parametrize("symbol, seed", [("MNQ", 1), ("MES", 3)])
def test_the_simulator_matches_the_engine_at_the_stressed_terms(symbol, seed):
    df = walk("2023-10-30 00:00:00", 12, seed, scale=1.2 if symbol == "MNQ" else 0.5, price=15000.0 if symbol == "MNQ" else 4300.0)
    rows = build_rows(df, seed)
    start = dt.date(2023, 10, 31)
    market, signals = cached(df, start, rows)
    end_ts = df.index[-1] + pd.Timedelta(minutes=1)
    config = PassLabConfig(1000, 2.0, 2, None, True, 0.55, "first_signal")
    first_bars = np.array([np.searchsorted(market.ts_ns, session_anchor_utc(start, "globex_reopen", SESSIONS).value)])
    end_bars = np.array([np.searchsorted(market.ts_ns, end_ts.value)])
    stressed = stressed_rules(RULES)

    def outcome(rules, ticks):
        case = ParityCase(symbol, "A", None, config)

        def factory():
            return PassLabPolicy(Scripted(rows, symbol), config, CONTRACTS[symbol].point_value, max_micros(rules_for(config, rules)), HOLDING)

        return (engine_outcome(df, case, start, end_ts, factory, CONTRACTS, rules, SESSIONS, ticks),
                fast_outcomes(market, signals, case, first_bars, end_bars, CONTRACTS, rules, ticks)[0])

    engine, fast = outcome(stressed, 2)
    assert differences(engine, fast) == []
    assert fast.fills["n_entries"] > 0
    assert outcome(RULES, 1)[0].balance != engine.balance       # the terms really reached both


def test_stressed_summary_by_hand():
    from tests.test_pass_lab_aggregate import N, WEIGHTS
    status = np.full((5, N), STATUS_FAILED, dtype=np.int8)
    status[0][:30] = STATUS_PASSED
    status[1:, :12] = STATUS_PASSED
    row = summarize_stress(status, WEIGHTS[60])
    assert row["pass_rate"] == 0.25 and row["null_pass_rate"] == 0.10 and row["gap"] == pytest.approx(0.15)
    assert row["gap_ci"][0] <= row["gap"] <= row["gap_ci"][1]


def test_the_parity_stage_names_a_or_null_on_each_instrument_and_cannot_grow_past_its_cap():
    cases = [PARITY_CASES[i] for i in STRESS_CASES]
    assert {(c.symbol, c.strategy) for c in cases} == {("MNQ", "A"), ("MNQ", "B"), ("MES", "A"), ("MES", "B")}
    from propbt.research.pass_lab.run_parity import STRESS_ROUNDS
    assert len(STRESS_ROUNDS) == 4     # the first round plus at most 3 growths
    assert stress_starts(779, 3) == [0, 389, 778]


def test_stress_parity_fails_on_a_mismatch_or_a_missing_fill_type():
    everything = {name: 1 for name in STRESS_REQUIRED_FILLS}
    assert stress_verdict({"mismatches": 0, "fills": everything}) == []
    assert stress_verdict({"mismatches": 2, "fills": everything}) == ["2 mismatches"]
    assert missing_fills({**everything, "n_mll": 0}) == ["n_mll"]
    assert stress_verdict({"mismatches": 0, "fills": {**everything, "n_tp": 0}}) == ["never reached n_tp"]


@pytest.mark.parametrize("days, periods", [(0, 1), (29, 1), (30, 2), (59, 2), (60, 3), (84, 3)])
def test_billing_periods_by_hand(days, periods):
    assert billing_periods(np.array([1000]), np.array([1000 + days]))[0] == periods


def test_periods_per_pass_is_every_attempts_periods_over_the_passes_and_undefined_at_none():
    assert periods_per_pass(np.array([1, 2, 3, 2]), np.array([True, False, False, True])) == 4.0
    assert periods_per_pass(np.array([1, 2]), np.array([False, False])) is None


def test_a_config_row_bills_from_the_real_dates():
    from tests.test_pass_lab_aggregate import DAYS, N, STARTS, WEIGHTS, fake_arrays
    arrays = fake_arrays(0.0, 0.0)
    arrays["end_pos"][:] = np.arange(N, dtype=np.int16)      # every attempt ends on its start day: one period each
    arrays["end_pos"][0][0] = 30                             # one attempt runs 30 calendar days: two
    arrays["status"][0][:3] = STATUS_PASSED
    arrays["status"][1, :2] = STATUS_PASSED
    row = summarize_config(arrays, STARTS, WEIGHTS, DAYS)
    assert row["billing_periods_per_pass"] == pytest.approx((N + 1) / 3)
    assert row["null_billing_periods_per_pass"] == pytest.approx(4 * N / 2)


def test_zero_passes_are_undefined_in_periods_too():
    from tests.test_pass_lab_aggregate import DAYS, STARTS, WEIGHTS, fake_arrays
    row = summarize_config(fake_arrays(0.0, 0.0), STARTS, WEIGHTS, DAYS)
    assert row["billing_periods_per_pass"] is None and row["null_billing_periods_per_pass"] is None


# ---- item 4: max-T ----------------------------------------------------------------------------------------------

def test_max_t_by_hand():
    rates = np.array([[0.1, 0.2, 0.3, 0.4]])
    t_a, t_seed = studentized_gaps(np.array([0.5]), rates)
    assert t_a[0] == pytest.approx((0.5 - 0.25) / np.std(rates, ddof=1))
    others = np.array([0.2, 0.3, 0.4])
    assert t_seed[0, 0] == pytest.approx((0.1 - others.mean()) / others.std(ddof=1))


def test_a_seed_is_left_out_of_its_own_spread_so_its_t_is_not_capped():
    """With itself in the spread, an outlier among n seeds can never exceed (n - 1) / sqrt(n)."""
    rates = np.array([[0.90, 0.10, 0.11, 0.09, 0.10, 0.11, 0.09, 0.10, 0.11, 0.09]])
    _, t_seed = studentized_gaps(np.array([0.1]), rates)
    assert t_seed[0, 0] > (rates.shape[1] - 1) / np.sqrt(rates.shape[1])


def test_undefined_values_are_counted_not_hidden():
    a = np.array([0.5, 0.1, 0.2])
    nulls = np.array([
        [0.2, 0.2, 0.2, 0.2],      # zero spread, and A is above the identical seeds
        [0.1, 0.1, 0.1, 0.1],      # zero spread, and A is level
        [0.3, 0.1, 0.1, 0.1],      # only seed 0's "others" have zero spread
    ])
    summary = max_t_summary(a, nulls)
    assert summary["zero_spread_configs"] == 2
    assert summary["zero_spread_a_above"] == 1
    assert summary["seed_undefined_cells"] == 1
    assert summary["seed_largest"][0] is None       # seed 0's only defined config would be undefined
    assert all(v is not None for v in summary["seed_largest"][1:])
    assert summary["a_largest"] is not None and summary["a_rank"] >= 1
    assert json.loads(json.dumps(summary, allow_nan=False)) == summary


def test_all_zero_spread_gives_no_t_at_all():
    summary = max_t_summary(np.array([0.5]), np.array([[0.2, 0.2, 0.2]]))
    assert summary["a_largest"] is None and summary["a_rank"] is None and summary["seed_largest"] == [None, None, None]


def test_rounding_on_identical_seeds_counts_as_zero_spread():
    rate = 1 / 779 * 37
    summary = max_t_summary(np.array([0.5]), np.array([[rate] * 20]))
    assert summary["zero_spread_configs"] == 1


# ---- item 7: the freeze -------------------------------------------------------------------------------------------

def _repo(tmp_path: Path) -> Path:
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "test")
    (tmp_path / "docs").mkdir()
    (tmp_path / "frozen.py").write_text("x = 1\n", encoding="utf-8")
    manifest = tmp_path / "docs" / "inputs.json"
    manifest.write_text(json.dumps({"files": {"frozen.py": "h"}}), encoding="utf-8")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    return manifest


def _git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def test_no_tag_means_not_anchored(tmp_path):
    manifest = _repo(tmp_path)
    assert freeze.anchor_problems(manifest, tmp_path, "t") == ["the tag t does not exist"]


def test_an_unchanged_tree_is_anchored_even_after_later_doc_commits(tmp_path):
    manifest = _repo(tmp_path)
    _git(tmp_path, "tag", "-a", "t", "-m", "pre-grid")
    (tmp_path / "docs" / "other.md").write_text("later\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "docs")
    assert freeze.anchor_problems(manifest, tmp_path, "t") == []


def test_line_endings_alone_are_not_a_difference(tmp_path):
    manifest = _repo(tmp_path)
    _git(tmp_path, "tag", "-a", "t", "-m", "pre-grid")
    (tmp_path / "frozen.py").write_bytes(b"x = 1\r\n")
    assert freeze.anchor_problems(manifest, tmp_path, "t") == []


def test_a_commit_that_changes_a_frozen_file_and_the_manifest_together_is_caught(tmp_path):
    manifest = _repo(tmp_path)
    _git(tmp_path, "tag", "-a", "t", "-m", "pre-grid")
    (tmp_path / "frozen.py").write_text("x = 2\n", encoding="utf-8")
    manifest.write_text(json.dumps({"files": {"frozen.py": "h2"}}), encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "quiet edit")
    problems = freeze.anchor_problems(manifest, tmp_path, "t")
    assert "docs/inputs.json differs from t" in problems and "frozen.py differs from t" in problems
    with pytest.raises(freeze.FrozenInputsChanged, match="not anchored"):
        freeze.require_anchored(manifest, tmp_path, "t")


def test_a_tag_off_this_history_is_refused(tmp_path):
    manifest = _repo(tmp_path)
    _git(tmp_path, "checkout", "-q", "-b", "side")
    (tmp_path / "side.md").write_text("side\n", encoding="utf-8")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "side")
    _git(tmp_path, "tag", "t")
    _git(tmp_path, "checkout", "-q", "-")
    assert freeze.anchor_problems(manifest, tmp_path, "t") == ["t is not an ancestor of HEAD"]


def _digest_setup(tmp_path):
    _repo(tmp_path)
    _git(tmp_path, "tag", "-a", "t", "-m", "pre-grid")
    grid = tmp_path / "grid"
    (grid / "MNQ").mkdir(parents=True)
    (grid / "MNQ" / "a.npz").write_bytes(b"one")
    digest = tmp_path / "docs" / "digest.json"
    freeze.write_grid_digest(grid, digest, tmp_path, "t")
    return grid, digest


def test_an_uncommitted_digest_is_refused_and_a_committed_one_passes(tmp_path):
    grid, digest = _digest_setup(tmp_path)
    assert freeze.grid_digest_problems(grid, digest, tmp_path, "t") == ["digest.json is not committed as it stands"]
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "digest")
    assert freeze.grid_digest_problems(grid, digest, tmp_path, "t") == []


@pytest.mark.parametrize("change, wanted", [
    (lambda grid: (grid / "MNQ" / "a.npz").write_bytes(b"two"), "grid/MNQ/a.npz differs from the digest"),
    (lambda grid: (grid / "MNQ" / "b.npz").write_bytes(b"new"), "grid/MNQ/b.npz differs from the digest"),
    (lambda grid: (grid / "MNQ" / "a.npz").unlink(), "grid/MNQ/a.npz differs from the digest"),
])
def test_any_change_to_the_grid_files_after_the_digest_is_refused(tmp_path, change, wanted):
    grid, digest = _digest_setup(tmp_path)
    _git(tmp_path, "add", "docs")
    _git(tmp_path, "commit", "-q", "-m", "digest")
    change(grid)
    assert freeze.grid_digest_problems(grid, digest, tmp_path, "t") == [wanted]


def test_a_tag_moved_after_the_digest_is_seen(tmp_path):
    grid, digest = _digest_setup(tmp_path)
    _git(tmp_path, "add", "docs")
    _git(tmp_path, "commit", "-q", "-m", "digest")
    _git(tmp_path, "tag", "-f", "-a", "t", "-m", "moved")
    assert freeze.grid_digest_problems(grid, digest, tmp_path, "t") == ["t has moved since the digest was written"]


def test_a_deleted_cache_file_is_a_difference_not_a_skipped_check():
    frozen = {"cache": {"reports/E2/cache/MNQ_bars.npz": "abc"}}
    now = {"cache": {"reports/E2/cache/MNQ_bars.npz": "missing"}}
    assert freeze.changed_inputs(frozen, now) == ["cache: reports/E2/cache/MNQ_bars.npz"]


def test_the_manifest_lists_everything_item_7_names():
    files = freeze.input_manifest(include_data=False)["files"]
    for name in ("report_only", "stats", "aggregate", "run_grid", "freeze", "cache", "run_signals", "fastsim", "grid", "policy", "signals", "guard"):
        assert f"propbt/research/pass_lab/{name}.py" in files, name
    assert "propbt/config/data.yaml" in files
    assert len(freeze.CACHE_FILES) == 4


def test_run_signals_refuses_once_the_cache_is_frozen(monkeypatch):
    monkeypatch.setattr(run_signals, "cache_is_frozen", lambda: True)
    monkeypatch.setattr("sys.argv", ["run_signals"])
    with pytest.raises(SystemExit, match="frozen"):
        run_signals.main()
