"""The Eval Lab simulator: each thing it adds to E2's, and that with those switched off it IS E2's."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from propbt.data.rolls import RollSchedule, RollSwitch
from propbt.eval_lab import sim
from propbt.eval_lab.market import build_market, roll_flags
from propbt.research.pass_lab import fastsim
from propbt.research.pass_lab.grid import PassLabConfig
from tests.eval_lab_support import (
    MINUTE,
    RULES,
    SPEC,
    START,
    bars,
    one_attempt,
    signals,
)

FLAT = (100.0, 100.5, 99.5, 100.0)
FEE = RULES.commissions["MNQ"]
PV = SPEC.point_value


def _net(points, contracts=1):
    return RULES.start_balance + points * PV * contracts - FEE * contracts


def test_stop_entry_fills_at_the_level_and_measures_stop_and_target_from_it():
    market = bars([FLAT, (100.0, 111.0, 100.0, 110.0), (110.0, 131.0, 110.0, 130.0)])
    row = {"bar_i": 0, "side": 1, "kind": sim.KIND_STOP, "level": 110.0, "sl_points": 20.0, "tp_points": 20.0}
    out = one_attempt(market, [row])
    # filled at 110 + 1 tick, target at 130 (level + 20, not fill + 20)
    assert out["n_tp"] == 1 and out["balance"] == pytest.approx(_net(130.0 - 110.25))


def test_stop_entry_gapped_through_fills_at_the_open():
    market = bars([FLAT, (115.0, 116.0, 114.0, 115.0), (115.0, 116.0, 89.0, 90.0)])
    row = {"bar_i": 0, "side": 1, "kind": sim.KIND_STOP, "level": 110.0, "sl_points": 20.0, "tp_points": 40.0}
    out = one_attempt(market, [row])
    assert out["n_sl"] == 1 and out["events"] & sim.EV_GAP_THROUGH_ENTRY
    assert out["balance"] == pytest.approx(_net((90.0 - 0.25) - (115.0 + 0.25)))


def test_the_flipped_side_enters_at_the_same_price_with_mirrored_levels():
    market = bars([FLAT, (115.0, 116.0, 114.0, 115.0), (115.0, 116.0, 69.0, 70.0)])
    row = {"bar_i": 0, "side": -1, "trigger": 1, "kind": sim.KIND_STOP, "level": 110.0, "sl_points": 20.0,
           "tp_points": 40.0}
    out = one_attempt(market, [row])
    # short filled at the same open less a tick; target at level - 40 = 70
    assert out["n_tp"] == 1 and out["balance"] == pytest.approx(RULES.start_balance + (114.75 - 70.0) * PV - FEE)


def test_scripted_exit_closes_at_that_bars_close():
    market = bars([FLAT, (101.0, 102.0, 100.0, 101.0), (101.0, 106.0, 101.0, 105.0), FLAT])
    out = one_attempt(market, [{"bar_i": 0, "side": 1, "exit_i": 2}])
    assert out["n_exit"] == 1 and out["balance"] == pytest.approx(_net((105.0 - 0.25) - 101.25))
    same_bar = one_attempt(market, [{"bar_i": 0, "side": 1, "exit_i": 1}])
    assert same_bar["n_exit"] == 1 and same_bar["balance"] == pytest.approx(_net(100.75 - 101.25))


def test_a_daily_limit_crossed_inside_the_exit_bar_comes_before_the_scripted_exit():
    # 10 micros: the low of the exit bar is -1,000 -> the daily lock, although the close is a profit
    market = bars([FLAT, (100.0, 100.5, 99.5, 100.0), (100.0, 101.0, 49.0, 101.0)])
    out = one_attempt(market, [{"bar_i": 0, "side": 1, "contracts": 10, "exit_i": 2}])
    assert out["n_lock"] == 1 and out["n_exit"] == 0 and out["balance"] < RULES.start_balance - 900


def test_no_contracts_is_a_skipped_trade_not_an_order():
    out = one_attempt(bars([FLAT, FLAT, FLAT]), [{"bar_i": 0, "side": 1, "contracts": 0}])
    assert out["n_skipped"] == 1 and out["n_entries"] == 0


def test_an_excluded_day_takes_no_position_and_is_not_counted_as_a_refusal():
    market = bars([FLAT, FLAT, FLAT])
    day = dt.date.fromordinal(int(market["label"][0]))
    out = one_attempt(market, [{"bar_i": 0, "side": 1}], excluded_days={day})
    assert out["n_entries"] == 0 and out["n_rejected"] == 0


def _schedule(close_minute: int, open_minute: int) -> RollSchedule:
    at = lambda m: START + pd.Timedelta(minutes=m)
    return RollSchedule((RollSwitch(at(close_minute), at(open_minute), "MNQU4", "MNQZ4"),))


def test_roll_flags_follow_the_engine_steps():
    ts = np.array([START.value + i * MINUTE for i in range(6)], dtype=np.int64)
    before, end = roll_flags(ts, _schedule(3, 4))
    assert list(np.flatnonzero(before)) == [4]
    assert list(np.flatnonzero(end)) == [2, 3]       # ends at or after the close, new contract not open yet


def test_a_position_is_closed_on_the_last_bar_before_a_contract_switch():
    prices = [FLAT, (101.0, 102.0, 100.0, 101.0), (101.0, 104.0, 101.0, 103.0), (200.0, 201.0, 199.0, 200.0),
              (200.0, 201.0, 199.0, 200.0)]
    out = one_attempt(bars(prices), [{"bar_i": 0, "side": 1}, {"bar_i": 2, "side": 1}], schedule=_schedule(3, 3))
    assert out["n_roll"] == 1 and out["n_entries"] == 1       # the order decided at the close is cancelled
    assert out["balance"] == pytest.approx(_net((103.0 - 0.25) - 101.25))


def _random_market(rng, n_days: int, per_day: int):
    n = n_days * per_day
    close = 1000 + np.cumsum(rng.integers(-12, 13, n)) * 0.25
    open_ = np.concatenate(([1000.0], close[:-1]))
    high = np.maximum(open_, close) + rng.integers(0, 8, n) * 0.25
    low = np.minimum(open_, close) - rng.integers(0, 8, n) * 0.25
    days = np.repeat(np.arange(n_days), per_day)
    return bars(list(zip(open_, high, low, close, strict=True)), days=list(days))


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("dll_on", [True, False])
def test_with_nothing_new_switched_on_it_is_e2s_simulator(seed, dll_on):
    """Random walks, random signals, both simulators, field by field over many starts."""
    rng = np.random.default_rng(seed)
    market_bars = _random_market(rng, n_days=30, per_day=200)
    n = len(market_bars["ts_ns"])
    bar_i = np.sort(rng.choice(n - 1, size=200, replace=False))
    stops = rng.choice([4.0, 10.0, 25.0], size=len(bar_i))
    contracts = rng.integers(1, 40, len(bar_i)).astype(np.int32)
    side = rng.choice([-1, 1], size=len(bar_i)).astype(np.int8)
    config = PassLabConfig(500, 2.0, 2, 1500.0, dll_on, 0.55, "first_signal")

    market = build_market(market_bars, None)
    old_market = fastsim.make_market({**market_bars, "flat_before": market.flat_before, "flat_end": market.flat_end,
                                      "entry_refused": market.entry_refused,
                                      "decision_blocked": market.decision_blocked})
    old_run = fastsim.SignalArrays(bar_i.astype(np.int32), side, contracts, stops, stops * 2,
                                   np.zeros(len(bar_i), bool), np.zeros(len(bar_i), bool))
    new_run = signals([
        {"bar_i": int(i), "side": int(s), "contracts": int(k), "sl_points": float(p), "tp_points": float(p * 2)}
        for i, s, k, p in zip(bar_i, side, contracts, stops, strict=True)
    ])
    first = np.arange(0, n - 2000, 200)
    ends = first + 2000
    old = fastsim.simulate(old_market, old_run, fastsim.make_terms(config, RULES, SPEC, 1), first, ends)
    rules = RULES if dll_on else __import__("dataclasses").replace(RULES, daily_loss_limit=None)
    new = sim.simulate(market, new_run, sim.make_terms(rules, SPEC, 1, 2, 1500.0), first, ends)
    for name in fastsim.FIELDS:
        np.testing.assert_array_equal(new[name], old[name], err_msg=name)
    np.testing.assert_array_equal(new["balance"], old["balance"])
    assert new["n_entries"].sum() > 0 and (new["status"] == sim.STATUS_FAILED).any()
