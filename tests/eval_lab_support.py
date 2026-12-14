"""Hand-built markets and signals for the Eval Lab tests. No market data."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from propbt.config import load_contracts, load_prop_rules
from propbt.eval_lab.market import build_market
from propbt.eval_lab.sim import NO_EXIT, SignalArrays, make_terms, simulate

SPEC = load_contracts()["MNQ"]
RULES = load_prop_rules()
MINUTE = 60_000_000_000
START = pd.Timestamp("2024-03-04 15:00", tz="UTC")


def bars(prices, days=None, start=START) -> dict[str, np.ndarray]:
    """`prices`: one (open, high, low, close) per minute. `days`: the trading-day offset of each bar."""
    n = len(prices)
    days = [0] * n if days is None else days
    base = dt.date(2024, 3, 4).toordinal()
    o, h, low, c = (np.array([p[i] for p in prices], dtype=np.float64) for i in range(4))
    label = np.array([base + d for d in days], dtype=np.int32)
    return {
        "ts_ns": np.array([start.value + i * MINUTE for i in range(n)], dtype=np.int64),
        "open": o, "high": h, "low": low, "close": c, "label": label, "wall_day": label.copy(),
        "session": np.full(n, 3, dtype=np.int8),
    }


def signals(rows) -> SignalArrays:
    """`rows`: dicts with bar_i, side and any of the SignalArrays fields."""
    defaults = {"trigger": None, "kind": 0, "level": 0.0, "contracts": 1, "sl_points": np.inf, "tp_points": np.inf,
                "exit_i": NO_EXIT, "cap_binds": False, "floor_overshoots": False}
    columns = {name: [row.get(name, default) for row in rows] for name, default in defaults.items()}
    columns["trigger"] = [row.get("trigger") or row["side"] for row in rows]
    return SignalArrays(
        bar_i=np.array([r["bar_i"] for r in rows], dtype=np.int64),
        side=np.array([r["side"] for r in rows], dtype=np.int8),
        trigger=np.array(columns["trigger"], dtype=np.int8), kind=np.array(columns["kind"], dtype=np.int8),
        level=np.array(columns["level"], dtype=np.float64),
        contracts=np.array(columns["contracts"], dtype=np.int32),
        sl_points=np.array(columns["sl_points"], dtype=np.float64),
        tp_points=np.array(columns["tp_points"], dtype=np.float64),
        exit_i=np.array(columns["exit_i"], dtype=np.int64),
        cap_binds=np.array(columns["cap_binds"], dtype=bool),
        floor_overshoots=np.array(columns["floor_overshoots"], dtype=bool),
    )


def one_attempt(market_bars, rows, *, max_trades=10, profit_stop=None, slippage=1, rules=RULES, **market_kwargs):
    """One attempt over all the bars; every field as a scalar."""
    market = build_market(market_bars, market_kwargs.pop("holding", None), **market_kwargs)
    terms = make_terms(rules, SPEC, slippage, max_trades, profit_stop)
    result = simulate(market, signals(rows), terms, np.array([0]), np.array([len(market.ts_ns)]))
    return {name: (values if name == "by_session" else values[0]) for name, values in result.items()}
