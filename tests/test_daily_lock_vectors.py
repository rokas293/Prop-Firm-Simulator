"""R1: the engine side of tests/fixtures/daily_lock_vectors.json (the browser's twin is
app/frontend/src/chart/dailyLockRule.test.ts). Same bars, same limit, same expected lock bar and exit."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from propbt.config import PropRulesConfig, load_contracts, load_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.convention import V2
from propbt.engine.events import Order, OrderType, Side
from tests.conftest import make_ohlcv

DATA = json.loads((Path(__file__).parent / "fixtures" / "daily_lock_vectors.json").read_text(encoding="utf-8"))


class OpenAt:
    """Decides the entry on the bar before `entry_index`, so it fills at that bar's open."""

    def __init__(self, ts, side, contracts, sl, tp):
        self.ts, self.side, self.contracts, self.sl, self.tp = ts, side, contracts, sl, tp

    def on_bar(self, state):
        if state.bar.ts != self.ts:
            return []
        return [Order(ts=state.bar.ts, symbol=state.symbol, side=self.side, order_type=OrderType.MARKET,
                      contracts=self.contracts, sl_points=self.sl, tp_points=self.tp)]


@pytest.mark.parametrize("v", DATA["cases"], ids=[c["name"][:60] for c in DATA["cases"]])
def test_the_engine_locks_where_the_vector_says(v):
    start = pd.Timestamp(DATA["start_ts"])
    idx = pd.date_range(start, periods=len(v["bars"]), freq="1min")
    o, h, l, c = zip(*v["bars"])
    df = make_ohlcv(idx, list(o), list(h), list(l), list(c), [10] * len(idx))
    cfg = PropRulesConfig(
        start_balance=float(v["balance"]), profit_target=100000.0, mll_initial_offset=5000.0,
        mll_freeze_trigger_balance=None, mll_freeze_floor=None, daily_loss_limit=float(v["limit"]),
        consistency_max_pct=None, max_open_contracts=5, commissions={"MNQ": 0.0}, mll_type="static",
    )
    side = Side.LONG if v["side"] == "long" else Side.SHORT
    r = run_backtest(
        df, symbol="MNQ", strategy=OpenAt(idx[v["entry_index"] - 1], side, v["contracts"], v["sl_points"], v["tp_points"]),
        contracts=load_contracts(), prop_rules_config=cfg, sessions_config=load_sessions(),
        slippage_ticks=0, convention=V2,
    )
    locked = [i for i, row in enumerate(r.equity_log) if row.daily_locked]
    exits = [f for f in r.fills if f.fill_type.value != "entry"]
    exp = v["expect"]
    if exp["lock_index"] is None:
        assert not locked
    else:
        assert locked and locked[0] == exp["lock_index"], (locked[:3], exp)
    if exp["exit_price"] is None:
        assert not exits
    else:
        assert len(exits) == 1
        assert exits[0].price == exp["exit_price"]
        assert exits[0].fill_type.value in (exp["exit_type"], "daily_lock_flatten") and (
            exp["exit_type"] != "daily_lock" or exits[0].fill_type.value == "daily_lock_flatten")
