"""E2's statistics, on data small enough to check by hand."""
from __future__ import annotations

import numpy as np
import pytest

from propbt.research.pass_lab.fastsim import EV_DLL_LOCK, EV_TARGET_HIT, STATUS_FAILED, STATUS_INCOMPLETE, STATUS_PASSED
from propbt.research.pass_lab.stats import (
    FIXED_SET_STARTS, accounts_per_pass, block_weights, chained_accounts, ci, evidence, fail_split, gap_samples,
    independent_curve, joint_digest, neighbour_keys, outcome_digest, pass_rate_samples, selection_benchmark,
)


def test_block_weights_draw_exactly_n_starts_and_are_reproducible():
    w = block_weights(779, 60, resamples=50)
    assert (w.sum(axis=1) == 779).all()
    assert np.array_equal(w, block_weights(779, 60, resamples=50))
    assert not np.array_equal(w, block_weights(779, 20, resamples=50))


def test_blocks_are_contiguous_runs():
    w = block_weights(100, 10, resamples=1)[0]
    assert ((w > 0).sum()) >= 10
    assert w.max() <= 10


def test_pass_rate_is_unbiased_under_the_bootstrap():
    rng = np.random.default_rng(0)
    passes = rng.random((1, 779)) < 0.3
    samples = pass_rate_samples(passes, block_weights(779, 60, resamples=800))[:, 0]
    assert abs(samples.mean() - passes.mean()) < 0.01


def test_a_gap_is_paired_so_identical_runs_have_zero_width():
    passes = np.random.default_rng(1).random(300) < 0.4
    nulls = np.vstack([passes, passes])
    samples = gap_samples(passes, nulls, block_weights(300, 20, resamples=100))
    assert np.allclose(samples, 0.0)
    assert ci(samples) == (0.0, 0.0)


def test_block_length_widens_the_ci_on_clustered_outcomes():
    passes = (np.arange(780) // 60) % 2 == 0     # long runs of pass, then long runs of fail
    width = {}
    for block in (5, 60):
        low, high = ci(pass_rate_samples(passes[np.newaxis, :], block_weights(780, block, resamples=800))[:, 0])
        width[block] = high - low
    assert width[60] > width[5] * 1.5


def test_accounts_per_pass_is_undefined_at_zero():
    assert accounts_per_pass(0.0) is None
    assert accounts_per_pass(0.25) == 4.0


def test_fail_split_separates_mll_dll_dead_timeout_and_target_hit():
    status = np.array([STATUS_PASSED, STATUS_FAILED, STATUS_FAILED, STATUS_INCOMPLETE, STATUS_INCOMPLETE])
    events = np.array([0, 0, EV_DLL_LOCK, 0, EV_TARGET_HIT])
    split = fail_split(status, events)
    assert split == {"passed": 0.2, "mll": 0.2, "dll_dead": 0.2, "timeout": 0.4, "timeout_target_hit": 0.2}


def test_chained_accounts_by_hand():
    #            start: 0      1      2      3
    passed = np.array([False, False, True, False])
    end_i = np.array([0, 1, 2, 3])          # every account resolves on its own start date
    out = chained_accounts(passed, end_i, k_max=3)
    # account 1: 4 chains, 1 pass (start 2). account 2: starts 0,1,3 -> next 1,2,past: 2 at risk, 1 pass.
    # account 3: start 0 -> 2: 1 at risk, 1 pass.
    assert out["at_risk"] == [4, 2, 1]
    assert out["kaplan_meier"][0] == pytest.approx(0.25)
    assert out["kaplan_meier"][1] == pytest.approx(1 - 0.75 * 0.5)
    assert out["kaplan_meier"][2] == pytest.approx(1.0)


def test_a_long_account_skips_the_starts_it_covered():
    passed = np.array([False, True, True, True, False])
    end_i = np.array([3, 1, 2, 3, 4])       # start 0 runs through start 3, so its next account is start 4
    out = chained_accounts(passed, end_i, k_max=2)
    assert out["at_risk"] == [5, 1]         # account 2: only start 0 -> 4; start 4's next is past the list
    assert out["kaplan_meier"][1] == pytest.approx(1 - (1 - 3 / 5) * (1 - 0 / 1))


def test_the_fixed_set_is_calendar_safe_for_10_accounts_of_60_days():
    n = 779
    # The worst case for not being censored: every account fails after a full 60 days.
    passed = np.zeros(n, dtype=bool)
    end_i = np.minimum(np.arange(n) + 59, n - 1)
    out = chained_accounts(passed, end_i, k_max=10)
    assert FIXED_SET_STARTS == 239
    assert FIXED_SET_STARTS - 1 + 9 * 60 <= n - 1
    assert out["at_risk"][9] >= FIXED_SET_STARTS
    assert out["fixed_set"][9] == 0.0


def test_the_independent_curve_rises_toward_one():
    curve = independent_curve(0.3, k_max=3)
    assert curve == pytest.approx([0.3, 0.51, 0.657])


def test_digests_tell_runs_apart_and_ignore_sub_cent_noise():
    status, end_i, fills = np.array([0, 1]), np.array([5, 6]), np.array([2, 2])
    a = outcome_digest(status, end_i, fills, np.array([53000.0, 48000.0]))
    assert a == outcome_digest(status, end_i, fills, np.array([53000.000001, 48000.0]))
    assert a != outcome_digest(status, end_i, fills, np.array([53000.5, 48000.0]))
    assert joint_digest([a, a]) != joint_digest([a])


def test_the_selection_benchmark_by_hand():
    rates = np.array([[0.3, 0.2, 0.1],      # config 1
                      [0.1, 0.1, 0.4]])     # config 2
    # seed 0: 0.3-0.15=0.15, 0.1-0.25=-0.15 -> 0.15. seed 1: 0.2-0.2=0, 0.1-0.25=-0.15 -> 0. seed 2: 0.1-0.25, 0.4-0.1 -> 0.3
    assert selection_benchmark(rates) == pytest.approx([0.15, 0.0, 0.3])


def test_evidence_needs_both_conditions():
    bench = np.array([0.05, 0.10])
    assert evidence(0.12, 0.01, bench)
    assert not evidence(0.12, -0.01, bench)      # CI crosses zero
    assert not evidence(0.09, 0.01, bench)       # noise reached that far


def test_neighbours_stop_at_the_grid_edge():
    risks, targets = (250, 500, 750), (1.0, 1.5)
    assert neighbour_keys(risks, targets, 250, 1.0) == [(500, 1.0), (250, 1.5)]
    assert neighbour_keys(risks, targets, 500, 1.5) == [(250, 1.5), (750, 1.5), (500, 1.0)]
