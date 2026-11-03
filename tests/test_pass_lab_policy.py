"""E2's grid, sizing and wrapper rules (docs/experiments/E2_prereg.md sections 4-5)."""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import List

import pandas as pd
import pytest

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.engine.broker import Position
from propbt.engine.events import Bar, FillType, Order, OrderType, Side
from propbt.engine.restrictions import restrictions_for
from propbt.research.pass_lab.grid import (
    NOMINAL_CONFIGS_PER_INSTRUMENT, NULL_SEEDS, PARITY_CASES, PassLabConfig, all_configs, max_micros,
    parity_stage_1_indices, parity_start_indices, rules_for, size_for,
)
from propbt.research.pass_lab.policy import PassLabPolicy, build_policy, null_side
from propbt.sim.combine import run_combine_attempt
from propbt.strategy.base import BarState
from tests.conftest import make_ohlcv

CONFIG = PassLabConfig(1000, 3.0, 2, None, True, 0.55, "first_signal")
RULES = load_prop_rules()
HOLDING = restrictions_for(RULES).holding


# ---- grid --------------------------------------------------------------------

def test_the_grid_has_the_pre_registered_count():
    configs = all_configs()
    assert len(configs) == NOMINAL_CONFIGS_PER_INSTRUMENT == 640
    assert len({c.id for c in configs}) == 640
    assert len(NULL_SEEDS) == 20


def test_the_total_attempt_count_stated_in_the_prereg():
    assert 640 * 2 * (1 + len(NULL_SEEDS)) * 779 == 20_939_520


# ---- sizing ------------------------------------------------------------------

@pytest.mark.parametrize("symbol,risk,cont,mr", [
    ("MNQ", 250, 12, 15), ("MNQ", 500, 25, 31), ("MNQ", 750, 37, 46), ("MNQ", 1000, 50, 50), ("MNQ", 1500, 50, 50),
    ("MES", 250, 5, 6), ("MES", 500, 10, 12), ("MES", 750, 15, 18), ("MES", 1000, 20, 25), ("MES", 1500, 30, 37),
])
def test_the_sizing_table(symbol, risk, cont, mr):
    pv = load_contracts()[symbol].point_value
    assert size_for(risk, 10.0, pv, 50).contracts == cont
    assert size_for(risk, 8.0, pv, 50).contracts == mr


def test_the_cap_binds_only_when_the_risk_asks_for_more_than_50():
    assert not size_for(1000, 10.0, 2.0, 50).cap_binds       # exactly 50
    assert size_for(1000, 8.0, 2.0, 50).cap_binds            # 62 -> 50
    assert size_for(1500, 10.0, 2.0, 50).cap_binds           # 75 -> 50


def test_the_one_lot_floor_is_flagged_when_it_overshoots():
    size = size_for(40, 10.0, 5.0, 50)
    assert size.contracts == 1 and size.floor_overshoots
    assert not size_for(50, 10.0, 5.0, 50).floor_overshoots


def test_the_live_rules_give_50_micros_and_the_grid_sets_dll_and_consistency():
    assert max_micros(RULES) == 50
    on = rules_for(CONFIG, RULES)
    assert on.daily_loss_limit == 1000 and on.consistency_max_pct == 0.55
    off = rules_for(dataclasses.replace(CONFIG, dll_on=False, consistency=0.50), RULES)
    assert off.daily_loss_limit is None and off.consistency_max_pct == 0.50
    assert off.max_open_contracts == RULES.max_open_contracts and off.no_overnight


# ---- the wrapper -------------------------------------------------------------

class Scripted:
    """Inner strategy stand-in: returns whatever the test scripted for this bar's timestamp."""

    def __init__(self, script=None):
        self.script = script or {}
        self.calls = 0

    def on_bar(self, state: BarState) -> List[Order]:
        self.calls += 1
        return list(self.script.get(state.bar.ts, []))


def _signal(ts, sl=10.0, side=Side.LONG, reason="continuation:ny") -> Order:
    return Order(ts=ts, symbol="MNQ", side=side, order_type=OrderType.MARKET, contracts=1, sl_points=sl,
                 tp_points=sl * 1.5, reason=reason)


def _state(ts, day=dt.date(2024, 3, 6), balance=50000.0, session="ny", positions=None) -> BarState:
    bar = Bar(symbol="MNQ", ts=ts, open=100.0, high=101.0, low=99.0, close=100.0, volume=1, trading_day=day, session=session)
    return BarState(symbol="MNQ", i=0, bar=bar, history=pd.DataFrame(), open_positions=positions or {},
                    balance=balance, equity=balance, daily_locked=False, trading_day=day)


def _policy(config=CONFIG, script=None, **kw) -> PassLabPolicy:
    return PassLabPolicy(Scripted(script), config, point_value=2.0, max_contracts=50, holding=HOLDING, **kw)


NOON = pd.Timestamp("2024-03-06 17:00:00", tz="UTC")     # 12:00 ET, a Wednesday


def test_sizes_by_each_legs_own_stop_and_sets_the_target_including_3r():
    policy = _policy(script={NOON: [_signal(NOON, sl=8.0, reason="mean_reversion:ny")]})
    [order] = policy.on_bar(_state(NOON))
    assert order.contracts == 50 and order.tp_points == 24.0 and order.sl_points == 8.0
    assert order.side is Side.LONG
    assert policy.n_cap_binds == 1


def test_continuation_wins_when_both_legs_fire_on_one_bar():
    both = [_signal(NOON, sl=10.0), _signal(NOON, sl=8.0, reason="mean_reversion:ny")]
    [order] = _policy(script={NOON: both}).on_bar(_state(NOON))
    assert order.reason == "continuation:ny"


def test_a_signal_is_dropped_while_a_position_is_open_and_uses_no_slot():
    config = dataclasses.replace(CONFIG, max_trades=1)
    second = NOON + pd.Timedelta(minutes=5)
    policy = _policy(config, {NOON: [_signal(NOON)], second: [_signal(second)]})
    pos = Position("MNQ", Side.LONG, 1, 100.0, NOON, None, None)
    assert policy.on_bar(_state(NOON, positions={"MNQ": pos})) == []
    assert len(policy.on_bar(_state(second))) == 1


def test_max_trades_per_day_counts_orders_and_resets_on_the_next_trading_day():
    config = dataclasses.replace(CONFIG, max_trades=1)
    second, next_day = NOON + pd.Timedelta(minutes=5), NOON + pd.Timedelta(days=1)
    policy = _policy(config, {NOON: [_signal(NOON)], second: [_signal(second)], next_day: [_signal(next_day)]})
    assert len(policy.on_bar(_state(NOON))) == 1
    assert policy.on_bar(_state(second)) == []
    assert len(policy.on_bar(_state(next_day, day=dt.date(2024, 3, 7)))) == 1


def test_the_profit_stop_blocks_new_entries_from_the_days_first_balance():
    config = dataclasses.replace(CONFIG, profit_stop=1500.0)
    first, later = NOON - pd.Timedelta(minutes=30), NOON
    policy = _policy(config, {later: [_signal(later)]})
    assert policy.on_bar(_state(first, balance=51000.0)) == []       # the day opens at 51,000
    assert policy.on_bar(_state(later, balance=52500.0)) == []       # +1,500: stopped
    below = _policy(config, {later: [_signal(later)]})
    below.on_bar(_state(first, balance=51000.0))
    assert len(below.on_bar(_state(later, balance=52499.99))) == 1


@pytest.mark.parametrize("et,allowed", [
    ("16:08", True),    # fills 16:09, the last bar that can still be entered
    ("16:09", False),   # would fill at 16:10
    ("16:59", False),   # would fill at the 18:00 reopen, on the next trading day
])
def test_no_decision_from_one_bar_before_the_flat_by_time(et, allowed):
    ts = pd.Timestamp(f"2024-03-06 {et}", tz="America/New_York").tz_convert("UTC")
    orders = _policy(script={ts: [_signal(ts)]}).on_bar(_state(ts))
    assert bool(orders) is allowed


def test_decisions_are_allowed_again_after_the_reopen():
    ts = pd.Timestamp("2024-03-06 18:00", tz="America/New_York").tz_convert("UTC")
    assert len(_policy(script={ts: [_signal(ts)]}).on_bar(_state(ts, day=dt.date(2024, 3, 7), session="globex_reopen"))) == 1


def test_ny_only_arm_ignores_other_sessions_and_keeps_its_slots():
    config = dataclasses.replace(CONFIG, max_trades=1, session_arm="ny_only")
    early, ny = NOON - pd.Timedelta(hours=6), NOON
    policy = _policy(config, {early: [_signal(early, reason="continuation:london")], ny: [_signal(ny)]})
    assert policy.on_bar(_state(early, session="london")) == []
    assert len(policy.on_bar(_state(ny, session="ny"))) == 1


def test_the_legs_run_on_every_bar_even_when_the_wrapper_blocks():
    config = dataclasses.replace(CONFIG, max_trades=1)
    policy = _policy(config, {NOON: [_signal(NOON)]})
    policy.on_bar(_state(NOON))
    policy.on_bar(_state(NOON + pd.Timedelta(minutes=1)))
    assert policy.inner.calls == 2


def test_the_entry_filter_hook_defaults_to_off_and_can_veto():
    veto = _policy(script={NOON: [_signal(NOON)]}, entry_filter=lambda state, signal: False)
    assert veto.on_bar(_state(NOON)) == []
    assert veto.n_orders == 0


# ---- the null ----------------------------------------------------------------

def test_null_direction_is_a_pure_function_of_seed_and_decision_time():
    ts = NOON.value
    assert null_side(3, ts) is null_side(3, ts)
    flips = [null_side(s, ts) for s in range(64)]
    assert Side.LONG in flips and Side.SHORT in flips


def test_null_direction_is_close_to_a_fair_coin():
    longs = sum(null_side(7, NOON.value + i * 60_000_000_000) is Side.LONG for i in range(4000))
    assert 1850 <= longs <= 2150


def test_null_replaces_the_signal_direction_and_nothing_else():
    wanted = null_side(5, NOON.value)
    other = Side.SHORT if wanted is Side.LONG else Side.LONG
    [order] = _policy(script={NOON: [_signal(NOON, side=other)]}, null_seed=5).on_bar(_state(NOON))
    assert order.side is wanted and order.contracts == 50 and order.tp_points == 30.0


def test_a_skipped_signal_does_not_shift_later_null_flips():
    later = NOON + pd.Timedelta(minutes=5)
    alone = _policy(script={later: [_signal(later)]}, null_seed=9).on_bar(_state(later))
    pos = Position("MNQ", Side.LONG, 1, 100.0, NOON, None, None)
    policy = _policy(script={NOON: [_signal(NOON)], later: [_signal(later)]}, null_seed=9)
    policy.on_bar(_state(NOON, positions={"MNQ": pos}))
    assert policy.on_bar(_state(later))[0].side is alone[0].side


# ---- factory -----------------------------------------------------------------

def test_build_policy_runs_the_real_legs_with_news_off():
    policy = build_policy(CONFIG, "MNQ", "A", load_contracts(), RULES, load_sessions())
    assert policy.inner.continuation is not None and policy.inner.mean_reversion is not None
    assert policy.inner.continuation.config.sl_points == 10.0
    assert policy.inner.mean_reversion.config.sl_points == 8.0
    assert policy.max_contracts == 50 and policy.point_value == 2.0


def test_build_policy_guards_strategy_and_seed():
    args = (load_contracts(), RULES, load_sessions())
    with pytest.raises(NotImplementedError):
        build_policy(CONFIG, "MNQ", "C", *args)
    with pytest.raises(ValueError):
        build_policy(CONFIG, "MNQ", "B", *args)
    with pytest.raises(ValueError):
        build_policy(CONFIG, "MNQ", "A", *args, null_seed=1)


# ---- through the real engine -------------------------------------------------

def test_a_50_micro_3r_trade_goes_through_the_unchanged_engine():
    start = dt.date(2024, 3, 6)
    sessions = load_sessions()
    trading_start = session_anchor_utc(start, "globex_reopen", sessions)
    idx = pd.date_range(trading_start - pd.Timedelta(hours=1), trading_start + pd.Timedelta(hours=3), freq="1min", tz="UTC")
    closes = [17000.0 + 0.25 * i for i in range(len(idx))]
    df = make_ohlcv(idx, closes, [c + 0.5 for c in closes], [c - 0.5 for c in closes], closes, [10] * len(idx))
    decision = trading_start + pd.Timedelta(minutes=5)

    def factory():
        return PassLabPolicy(Scripted({decision: [_signal(decision, reason="continuation:asia")]}), CONFIG,
                             point_value=2.0, max_contracts=50, holding=HOLDING)

    rules = rules_for(CONFIG, RULES)
    attempt = run_combine_attempt(df, "MNQ", factory, load_contracts(), rules, sessions, start_date=start, warmup_days=0)
    assert attempt.rejections == []
    entry, exit_ = attempt.fills[0], attempt.fills[1]
    assert entry.fill_type is FillType.ENTRY and entry.contracts == 50
    assert exit_.fill_type is FillType.TAKE_PROFIT
    assert exit_.price - entry.price == 30.0


# ---- parity sample -----------------------------------------------------------

def test_the_parity_sample_is_12_cases_6_per_instrument_covering_every_arm():
    assert len(PARITY_CASES) == 12
    assert sum(c.symbol == "MNQ" for c in PARITY_CASES) == 6
    configs = [c.config for c in PARITY_CASES]
    assert {c.strategy for c in PARITY_CASES} == {"A", "B"}
    assert {c.session_arm for c in configs} == {"first_signal", "ny_only"}
    assert {c.dll_on for c in configs} == {True, False}
    assert {c.consistency for c in configs} == {0.50, 0.55}
    assert {c.profit_stop for c in configs} == {None, 1500.0}
    assert {c.max_trades for c in configs} == {1, 2}
    assert {c.target_r for c in configs} == {1.0, 1.5, 2.0, 3.0}
    assert {c.risk_usd for c in configs} == {250, 500, 750, 1000, 1500}
    assert all(c.config in set(all_configs()) for c in PARITY_CASES)


def test_parity_starts_are_evenly_spaced_and_stage_1_spans_the_period():
    starts = parity_start_indices(779)
    assert len(starts) == len(set(starts)) == 50
    assert starts[0] == 0 and starts[-1] == 778
    stage_1 = parity_stage_1_indices(779)
    assert len(stage_1) == 10 and set(stage_1) <= set(starts)
    assert stage_1[0] == 0 and stage_1[-1] > 680
