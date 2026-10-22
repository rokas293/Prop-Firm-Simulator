"""R2 (rules_version 3): the Topstep $50k parameters as Topstep publishes them.

Source (checked 2026-10-22, quoted in docs/DATA_AND_RULES.md section 3):
- Trading Combine Parameters: "5 minis or 50 micros", "Micros and minis count at a 10:1 ratio".
- Consistency at Topstep: best day at or below 55%; "Best Day / 0.55 = Total Profit Needed" (a $1,800 best
  day -> $3,273); "It is not rounded, and there is no buffer"; the best day locks at 3:10 PM CT.
- Daily Loss Limit: "optional in the Trading Combine"; a breach is a forced break, not a fail.

The R1 values stay loadable (`prop_rules_r1.yaml`) and are pinned by the R1 golden reference.
"""
from __future__ import annotations

import dataclasses
import datetime as dt

import pandas as pd
import pytest
import yaml

from propbt.config import CAP_EPSILON, CONFIG_DIR, ContractSpec, contract_weight, load_contracts, load_prop_rules
from propbt.engine.broker import Broker
from propbt.engine.convention import V1, V2, V3
from propbt.engine.events import Bar, Order, OrderType, Side
from propbt.engine.prop_rules import PropRulesTracker

MES = ContractSpec(symbol="MES", point_value=5.0, tick_size=0.25, tick_value=1.25, is_micro=True)
MNQ = ContractSpec(symbol="MNQ", point_value=2.0, tick_size=0.25, tick_value=0.5, is_micro=True)
ZN = ContractSpec(symbol="ZN", point_value=1000.0, tick_size=0.015625, tick_value=15.625, is_micro=False)


# ---- the rule set as loaded --------------------------------------------------------------

def test_the_live_rule_set_is_topsteps_published_one():
    cfg = load_prop_rules()
    assert cfg.rules_version == 3
    assert cfg.max_open_contracts == 5.0 and cfg.micro_weight == 0.1
    assert cfg.consistency_max_pct == 0.55
    assert cfg.daily_loss_limit == 1000.0 and cfg.profit_target == 3000.0 and cfg.mll_initial_offset == 2000.0
    assert cfg.no_overnight and cfg.close_time == "16:10"      # the best day locks at 3:10 PM CT = 16:10 ET


def test_the_r1_rule_set_is_kept_verbatim_for_old_sessions_and_the_r1_golden():
    cfg = load_prop_rules("prop_rules_r1.yaml")
    assert cfg.rules_version == 2
    assert cfg.max_open_contracts == 5.0 and cfg.micro_weight == 1.0       # 5 contracts flat, micros at full weight
    assert cfg.consistency_max_pct == 0.50


def test_daily_loss_limit_is_optional(tmp_path, monkeypatch):
    raw = yaml.safe_load((CONFIG_DIR / "prop_rules.yaml").read_text(encoding="utf-8"))
    assert raw["daily_loss_limit"]["enabled"] is True                       # the research default: on
    raw["daily_loss_limit"]["enabled"] = False
    (tmp_path / "off.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    monkeypatch.setattr("propbt.config.CONFIG_DIR", tmp_path)
    off = load_prop_rules("off.yaml")
    assert off.daily_loss_limit is None                                     # no daily lock at all
    assert off.mll_initial_offset == 2000.0                                 # nothing else moves
    del raw["daily_loss_limit"]["enabled"]                                  # a file without the key = on
    (tmp_path / "missing.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    assert load_prop_rules("missing.yaml").daily_loss_limit == 1000.0


def test_conventions_versions():
    assert (V1.version, V2.version, V3.version) == (1, 2, 3)
    assert V3.worst_point and V3.flatten_worse_of and V3.mini_equivalent_cap and not V2.mini_equivalent_cap


# ---- the cap: 5 minis OR 50 micros, summed over every instrument -------------------------

def _broker(symbols=("MES",), cap=5.0, micro_weight=0.1):
    specs = {s.symbol: s for s in (MES, MNQ, ZN) if s.symbol in symbols}
    return Broker(contracts=specs, slippage_ticks=0, commissions={}, max_open_contracts=cap, micro_weight=micro_weight)


def _bar(symbol, minute):
    return Bar(symbol=symbol, ts=pd.Timestamp("2025-01-06 14:30", tz="UTC") + pd.Timedelta(minutes=minute),
               open=5000.0, high=5000.0, low=5000.0, close=5000.0, volume=1)


def _enter(broker, symbol, contracts, minute=0):
    broker.submit_order(Order(ts=_bar(symbol, minute).ts, symbol=symbol, side=Side.LONG,
                              order_type=OrderType.MARKET, contracts=contracts))
    broker.process_bar(_bar(symbol, minute))
    return broker.process_bar(_bar(symbol, minute + 1))


def test_fifty_micros_fit_and_fifty_one_do_not():
    ok = _broker()
    assert len(_enter(ok, "MES", 50)) == 1 and not ok.rejections           # 50 x 0.1 = 5.000000000000003 in floats
    over = _broker()
    assert _enter(over, "MES", 51) == []
    assert [r.reason for r in over.rejections] == ["position_limit"]


def test_micros_of_both_instruments_sum_against_one_cap():
    b = _broker(("MES", "MNQ"))
    assert len(_enter(b, "MNQ", 30)) == 1                                   # 3.0 of 5.0
    assert len(_enter(b, "MES", 20, minute=2)) == 1                         # 3.0 + 2.0 = 5.0: exactly at the cap
    assert not b.rejections
    full = _broker(("MES", "MNQ"))
    _enter(full, "MNQ", 30)
    assert _enter(full, "MES", 21, minute=2) == []                          # 5.1
    assert [r.reason for r in full.rejections] == ["position_limit"]


def test_a_full_size_contract_weighs_ten_micros():
    b = _broker(("MES", "ZN"))
    assert contract_weight(ZN, 0.1) == 1.0 and contract_weight(MES, 0.1) == 0.1
    assert len(_enter(b, "ZN", 4)) == 1                                     # 4.0 of 5.0
    assert len(_enter(b, "MES", 10, minute=2)) == 1                         # + 1.0 = 5.0
    over = _broker(("MES", "ZN"))
    _enter(over, "ZN", 4)
    assert _enter(over, "MES", 11, minute=2) == []                          # 5.1
    five = _broker(("ZN",))
    assert len(_enter(five, "ZN", 5)) == 1
    six = _broker(("ZN",))
    assert _enter(six, "ZN", 6) == []                                       # 5 minis, not 6


def test_the_external_book_counts_in_the_same_unit():
    b = _broker(("MES", "MNQ"))
    b.external_contracts = lambda ts: 3.0                                   # the other book holds 3.0 (30 micros)
    assert len(_enter(b, "MES", 20)) == 1
    b2 = _broker(("MES", "MNQ"))
    b2.external_contracts = lambda ts: 3.0
    assert _enter(b2, "MES", 21) == []


def test_a_rule_set_with_weight_one_is_the_plain_contract_count_it_always_was():
    b = _broker(cap=5.0, micro_weight=1.0)
    assert _enter(b, "MES", 6) == [] and [r.reason for r in b.rejections] == ["position_limit"]
    ok = _broker(cap=5.0, micro_weight=1.0)
    assert len(_enter(ok, "MES", 5)) == 1


def test_epsilon_is_far_below_one_micro():
    assert CAP_EPSILON < 1e-6 < 0.1


def test_the_stepper_applies_the_weight_only_under_convention_3():
    from propbt.config import load_sessions
    from propbt.engine.stepper import EngineStepper

    cfg = load_prop_rules()
    sessions = load_sessions()
    for conv, expected in ((V1, 1.0), (V2, 1.0), (V3, 0.1)):
        st = EngineStepper("MES", load_contracts(), cfg, sessions, convention=conv)
        assert st.broker.micro_weight == expected, conv


# ---- consistency: best day <= 55% of total profit, no rounding ---------------------------

def _tracker_with_best_day(best_day: float, total_profit: float, cfg=None):
    """Day 1 makes `best_day`, day 2 the rest; returns the tracker after day 2's closing bar."""
    cfg = dataclasses.replace(cfg or load_prop_rules(), daily_loss_limit=None)
    t = PropRulesTracker(cfg)
    d1, d2 = dt.date(2025, 1, 6), dt.date(2025, 1, 7)
    t.on_bar(pd.Timestamp(d1, tz="UTC"), d1, balance=50000.0 + best_day, equity=50000.0 + best_day)
    t.on_bar(pd.Timestamp(d2, tz="UTC"), d2, balance=50000.0 + total_profit, equity=50000.0 + total_profit)
    return t


def test_topsteps_worked_example_1800_best_day_needs_3273():
    # "$1,800 / 0.55 = $3,273": 3,272 is short (1800 / 3272 = 55.01%), 3,273 passes (54.99%).
    short = _tracker_with_best_day(1800.0, 3272.0)
    assert short.target_hit and short.consistency_passed is False and not short.passed
    ok = _tracker_with_best_day(1800.0, 3273.0)
    assert ok.consistency_passed is True and ok.passed


def test_55_percent_is_the_hard_line_not_50():
    # best day 1,650 of 3,000 profit is exactly 55%: at the line, which passes; 1,651 is over it.
    assert _tracker_with_best_day(1650.0, 3000.0).passed
    assert not _tracker_with_best_day(1651.0, 3000.0).passed
    # 52% of the profit: held under R1's 50%, a pass under Topstep's 55%.
    assert _tracker_with_best_day(1560.0, 3000.0).passed
    assert not _tracker_with_best_day(1560.0, 3000.0, load_prop_rules("prop_rules_r1.yaml")).passed


def test_the_target_moves_up_with_the_best_day():
    # profit 3,100 clears the 3,000 target but not best-day 2,000 / 0.55 = 3,636.4
    held = _tracker_with_best_day(2000.0, 3100.0)
    assert held.target_hit and not held.passed
    assert _tracker_with_best_day(2000.0, 3637.0).passed
