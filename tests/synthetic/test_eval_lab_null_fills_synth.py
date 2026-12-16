"""The fills of A1's random-entry baseline, worked out from the bars alone.

The coin can give the side the price is moving against (short on an upward break, long on a downward one). The
engine has no order for that, so parity.py supplies the fill itself (`NullEntryBroker`) and the parity certificate
compares the simulator with that supplement. This is the independent check of both: `hand_trades` takes nothing
from the strategy, the broker or the simulator. It reads the bars, applies the rules as written, and shares only
the coin (`null_side`), which is a random number, not a fill.

The synthetic market never opens a bar beyond an edge, so both sides also run on a copy of it in which every
break bar does (`gapped_market`).

  range    high and low of 09:30 to 09:44 ET
  break    the first bar from 09:45, before 11:30, that reaches an edge (both: the edge nearer the open)
  entry    at the edge, or at the open when the bar opens beyond it, then 1 tick against the side TRADED
  levels   stop 1 range and target 2 ranges from the EDGE, on the traded side
  exit     the stop first (1 tick of slippage), else the target (none), else the 15:54 bar's close (1 tick)
"""
from __future__ import annotations

import dataclasses
import math
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType
from propbt.engine.restrictions import restrictions_for
from propbt.eval_lab.context import load_context
from propbt.eval_lab.market import build_market
from propbt.eval_lab.parity import engine_broker
from propbt.eval_lab.run import prepare, resolve
from propbt.eval_lab.sim import make_terms, simulate
from propbt.eval_lab.strategies import get_strategy
from propbt.research.pass_lab.guard import load_in_sample
from propbt.research.pass_lab.policy import null_side
from propbt.research.pass_lab.signals import bar_chunk

pytestmark = pytest.mark.synthetic

SEEDS = (3, 11)
RISK_USD, TARGET_R = 500.0, 2.0
TICK, POINT_VALUE, COMMISSION, MAX_MICROS = 0.25, 2.0, 1.30, 50     # MNQ and the account, written out
CONFIG = SimpleNamespace(risk_usd=RISK_USD, target_r=TARGET_R, contracts=None, session_arm=None)


def hand_trades(df: pd.DataFrame, seed: int) -> list[dict]:
    """One dict per day the baseline trades, from the bars only."""
    et = df.index.tz_convert("America/New_York")
    minute = np.asarray(et.hour * 60 + et.minute)
    day = np.asarray(et.date)
    out = []
    for d in sorted(set(day)):
        today = day == d
        opening = df[today & (minute >= 9 * 60 + 30) & (minute < 9 * 60 + 45)]
        watched = df[today & (minute >= 9 * 60 + 45) & (minute < 11 * 60 + 30)]
        if opening.empty:
            continue
        high, low = opening["high"].max(), opening["low"].min()
        reached = watched[(watched["high"] >= high) | (watched["low"] <= low)]
        if reached.empty:
            continue
        bar_ts, bar = reached.index[0], reached.iloc[0]
        up, down = bar["high"] >= high, bar["low"] <= low
        if up and down:
            up = max(0.0, high - bar["open"]) <= max(0.0, bar["open"] - low)
        edge = high if up else low
        span = high - low
        contracts = min(MAX_MICROS, math.floor(RISK_USD / (span * POINT_VALUE)))
        if contracts == 0:
            continue

        decided = df.index[df.index.get_loc(bar_ts) - 1]
        side = null_side(seed, decided.value).sign
        gapped = bar["open"] > high if up else bar["open"] < low
        entry = (bar["open"] if gapped else edge) + side * TICK
        stop = edge - side * span
        target = edge + side * math.ceil(TARGET_R * span / TICK - 1e-9) * TICK

        held = df[today & (df.index >= bar_ts) & (minute < 15 * 60 + 55)]
        exit_ts, exit_price, kind = held.index[-1], held["close"].iloc[-1] - side * TICK, "close"
        for ts, b in held.iterrows():
            if (b["low"] <= stop) if side == 1 else (b["high"] >= stop):
                exit_ts, exit_price, kind = ts, stop - side * TICK, "stop"
                break
            if (b["high"] >= target) if side == 1 else (b["low"] <= target):
                exit_ts, exit_price, kind = ts, target, "target"
                break
        out.append({
            "day": d, "edge": float(edge), "break": 1 if up else -1, "side": side, "gapped": bool(gapped), "contracts": contracts,
            "entry_ts": bar_ts, "entry": float(entry), "exit_ts": exit_ts, "exit": float(exit_price), "kind": kind,
            "pnl": float(side * (exit_price - entry) * POINT_VALUE * contracts - COMMISSION * contracts),
        })
    return out


def gapped_market(df: pd.DataFrame) -> pd.DataFrame:
    """The same bars, except that each break bar now opens 3 points beyond the edge it breaks."""
    out = df.copy()
    for t in hand_trades(df, SEEDS[0]):       # which bar breaks, and which way, is the same for every seed
        ts, up = t["entry_ts"], t["break"] == 1
        opened = t["edge"] + (3.0 if up else -3.0)
        out.loc[ts, "open"] = opened
        out.loc[ts, "high"] = max(out.loc[ts, "high"], opened)
        out.loc[ts, "low"] = min(out.loc[ts, "low"], opened)
    return out


@pytest.fixture(scope="module")
def setup(synthetic_env):
    ctx = load_context()
    strategy = get_strategy("a1")
    df = load_in_sample("MNQ", data_version=1)
    # The account's costs, cap and flat time, with nothing that ends or locks a run.
    rules = dataclasses.replace(
        strategy.prop_rules(ctx.base_rules), profit_target=1e12, mll_initial_offset=1e12,
        mll_freeze_trigger_balance=1e18, mll_freeze_floor=0.0, daily_loss_limit=None,
    )
    return ctx, strategy, {"as_generated": df, "gapped": gapped_market(df)}, rules


@pytest.fixture(scope="module")
def hand(setup) -> dict[tuple[str, int], list[dict]]:
    return {(name, seed): hand_trades(df, seed) for name, df in setup[2].items() for seed in SEEDS}


def test_the_market_holds_every_kind_of_break_the_baseline_can_take(hand):
    """Otherwise the two tests below could pass without ever filling against the break."""
    for name, gapped in (("as_generated", False), ("gapped", True)):
        trades = [t for seed in SEEDS for t in hand[name, seed]]
        assert {t["gapped"] for t in trades} == {gapped}
        assert {(t["break"], t["side"]) for t in trades} == {(1, 1), (1, -1), (-1, 1), (-1, -1)}
        against = [t for t in trades if t["side"] != t["break"]]
        assert {t["kind"] for t in against} == {"stop", "target", "close"}


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("name", ["as_generated", "gapped"])
def test_the_engine_side_of_parity_fills_the_baseline_as_worked_out_by_hand(setup, hand, name, seed):
    ctx, strategy, frames, rules = setup
    df, expected = frames[name], hand[name, seed]
    with engine_broker(True):
        result = run_backtest(
            df, symbol="MNQ", strategy=strategy.engine_strategy(CONFIG, "MNQ", ctx, seed), contracts=ctx.contracts,
            prop_rules_config=rules, sessions_config=ctx.sessions, slippage_ticks=ctx.slippage_ticks,
        )
    entries = [f for f in result.fills if f.fill_type is FillType.ENTRY]
    exits = [f for f in result.fills if f.fill_type is not FillType.ENTRY]
    assert len(entries) == len(exits) == len(expected)
    names = {FillType.STOP_LOSS: "stop", FillType.TAKE_PROFIT: "target", FillType.SESSION_CLOSE_FLATTEN: "close"}
    for want, entry, exit_ in zip(expected, entries, exits, strict=True):
        got = (entry.ts, entry.side.sign, entry.contracts, entry.price, exit_.ts, names[exit_.fill_type], exit_.price)
        assert got == (want["entry_ts"], want["side"], want["contracts"], want["entry"], want["exit_ts"], want["kind"],
                       want["exit"]), want["day"]


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("name", ["as_generated", "gapped"])
def test_the_fast_simulator_books_the_baseline_as_worked_out_by_hand(setup, hand, name, seed):
    """One attempt per trading day, so each day's balance is that day's one trade."""
    ctx, strategy, frames, rules = setup
    df = frames[name]
    days = sorted({t["day"] for t in hand[name, seed]})
    end_ts = df.index[-1] + pd.Timedelta(minutes=1)
    bars = bar_chunk(df, df.index[0], end_ts, ctx.sessions)
    market = build_market(bars, restrictions_for(rules).holding)
    signals = strategy.record_window(df, "MNQ", 1, df.index[0].date() + pd.Timedelta(days=1), end_ts, ctx)
    run = prepare(strategy, resolve(signals, market, False), market, CONFIG, ctx.contracts["MNQ"], MAX_MICROS, seed)
    first = np.searchsorted(market.label, [d.toordinal() for d in days], side="left")
    last = np.searchsorted(market.label, [d.toordinal() for d in days], side="right")
    result = simulate(market, run, make_terms(rules, ctx.contracts["MNQ"], ctx.slippage_ticks, 1, None), first, last)

    want = {t["day"]: t for t in hand[name, seed]}
    for i, d in enumerate(days):
        trade = want[d]
        counts = (result["n_entries"][i], result["n_sl"][i], result["n_tp"][i], result["n_close"][i])
        assert counts == (1, trade["kind"] == "stop", trade["kind"] == "target", trade["kind"] == "close"), d
        assert result["balance"][i] == pytest.approx(rules.start_balance + trade["pnl"], abs=1e-6), d
