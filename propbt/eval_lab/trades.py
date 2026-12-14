"""An imported TradingView trade list as a strategy: replayed at fixed contracts (an export carries no stop, so
there is nothing to size risk from).

What is taken from the list is each trade's entry time, exit time and side. PRICES ARE OURS: the entry fills at
the open of the entry chart bar's first minute, the exit at the close of the exit chart bar's last minute, both on
our bars. The export's prices are on TradingView's contract series, so they are only used to reconcile: per trade
and in total, in points of P&L. An import outside tolerance, outside in-sample, without bars, or with overlapping
trades is refused, never trimmed.

One special case: a reversal (the next trade opens on the chart bar this one exits) is closed on the minute before
that entry, since the engine holds one position per symbol. That is also about where TradingView fills it.

Imports, and everything derived from them, live under the git-ignored data folder (licensed prices).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import ClassVar

import numpy as np
import pandas as pd

from propbt.config import data_dir
from propbt.engine.events import Order, OrderType, Side
from propbt.eval_lab.sim import KIND_MARKET
from propbt.eval_lab.strategies import (
    SIGNAL_DTYPES,
    EvalStrategy,
    bar_table,
    signal_arrays,
)
from propbt.research.pass_lab.guard import OutOfSampleRefused, in_sample_cut
from propbt.research.pass_lab.policy import null_side
from propbt.research.tv_export import read_trades
from propbt.strategy.base import BarState

PREFIX = "import_"
IMPORT_ID = re.compile(r"[0-9a-f]{12}")
DEFAULT_TOLERANCE = {
    "max_trade_points": 5.0,          # a trade reconciles when its P&L differs by no more than this
    "min_share_within": 0.90,         # at least this share of trades must
    "max_total_share": 0.10,          # and |our total - theirs| over their gross absolute points
}
_NO_LIMIT = 1_000_000


class ImportRefused(ValueError):
    def __init__(self, message: str, report: dict | None = None):
        super().__init__(message)
        self.report = report


def import_dir() -> Path:
    return data_dir() / "eval_lab_imports"


def manifest_path(import_id: str) -> Path:
    if not IMPORT_ID.fullmatch(import_id):
        raise KeyError(f"no such import {import_id!r}")
    return import_dir() / f"{import_id}.json"


def load_manifest(import_id: str) -> dict:
    path = manifest_path(import_id)
    if not path.exists():
        raise KeyError(f"no such import {import_id!r}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_imports() -> list[dict]:
    out = []
    for path in sorted(import_dir().glob("*.json")):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        out.append({k: v for k, v in manifest.items() if k != "trades"})
    return out


def reconcile(our_points: np.ndarray, their_points: np.ndarray, tolerance: dict) -> dict:
    diff = our_points - their_points
    gross = float(np.abs(their_points).sum())
    total_diff = float(diff.sum())
    within = float((np.abs(diff) <= tolerance["max_trade_points"] + 1e-9).mean())
    total_share = abs(total_diff) / gross if gross else (0.0 if total_diff == 0 else float("inf"))
    return {
        "trades": len(diff), "share_within": within, "median_abs_points": float(np.median(np.abs(diff))),
        "max_abs_points": float(np.abs(diff).max()), "our_total_points": float(our_points.sum()),
        "their_total_points": float(their_points.sum()), "total_diff_points": total_diff,
        "total_share": None if total_share == float("inf") else total_share,
        "accepted": within >= tolerance["min_share_within"] and total_share <= tolerance["max_total_share"],
    }


def resolve_trades(trades: pd.DataFrame, bars: pd.DataFrame, index: pd.DatetimeIndex, bar_minutes: int) -> list[dict]:
    """Each trade's decision, entry and exit bars in OUR data. `index` is the bars the engine walks."""
    if not len(trades):
        raise ImportRefused("the file holds no closed trade")
    cut = in_sample_cut()
    width = pd.Timedelta(minutes=bar_minutes)
    late = trades[(trades["entry_ts"] + width > cut) | (trades["exit_ts"] + width > cut)]
    if len(late):
        raise OutOfSampleRefused(
            f"{len(late)} trade(s) reach the in-sample cut ({cut}), first: trade {late['trade_no'].iloc[0]}. "
            "Export the in-sample range only."
        )
    trades = trades.sort_values(["entry_ts", "exit_ts"]).reset_index(drop=True)
    entry_i = index.searchsorted(trades["entry_ts"])
    exit_i = index.searchsorted(trades["exit_ts"] + width) - 1
    missing = [
        int(n) for n, i, j, a, b in zip(
            trades["trade_no"], entry_i, exit_i, trades["entry_ts"], trades["exit_ts"], strict=True)
        if i <= 0 or i >= len(index) or index[i] >= a + width or j < 0 or index[j] < b
    ]
    if missing:
        raise ImportRefused(f"{len(missing)} trade(s) have no bar in our data at their time, first: trade {missing[0]}")
    exit_i = exit_i.copy()
    reversals = 0
    for k in range(len(trades) - 1):
        if entry_i[k + 1] > exit_i[k]:
            continue
        same_chart_bar = trades["entry_ts"][k + 1] == trades["exit_ts"][k]
        if same_chart_bar and entry_i[k + 1] - 1 >= entry_i[k]:
            exit_i[k] = entry_i[k + 1] - 1
            reversals += 1
        else:
            raise ImportRefused(f"trades {trades['trade_no'][k]} and {trades['trade_no'][k + 1]} overlap: "
                                "one position at a time is supported")
    out = []
    ns = index.as_unit("ns").asi8
    opens, closes = bars["open"].reindex(index).to_numpy(), bars["close"].reindex(index).to_numpy()
    for k, row in enumerate(trades.itertuples()):
        sign = 1 if row.side == "long" else -1
        i, j = int(entry_i[k]), int(exit_i[k])
        out.append({
            "trade_no": int(row.trade_no), "side": sign, "decision_ts_ns": int(ns[i - 1]), "entry_ts_ns": int(ns[i]),
            "exit_ts_ns": int(ns[j]), "exit_decision_ts_ns": int(ns[j - 1]),
            "our_points": float(sign * (closes[j] - opens[i])),
            "their_points": float(sign * (row.exit_price - row.entry_price)),
        })
    if reversals:
        out[0]["reversals_moved"] = reversals
    return out


def import_trades(
    source: Path, chart_timezone: str, symbol: str, data_version: int, bar_minutes: int = 1,
    tolerance: dict | None = None, name: str | None = None,
) -> dict:
    """Read, resolve on our bars, reconcile, and store. Returns the manifest (without the trade rows)."""
    from propbt.eval_lab.cache import bars_frame
    from propbt.eval_lab.context import load_context

    if bar_minutes < 1:
        raise ImportRefused("bar_minutes must be at least 1")
    unknown = sorted(set(tolerance or {}) - set(DEFAULT_TOLERANCE))
    if unknown:
        raise ImportRefused(f"unknown tolerance keys: {unknown}")
    limits = {**DEFAULT_TOLERANCE, **(tolerance or {})}
    source = Path(source)
    content = source.read_bytes()
    trades = read_trades(source, chart_timezone)
    sessions = load_context().sessions
    df = bars_frame(symbol, data_version)
    rows = resolve_trades(trades, df, bar_table(df, sessions), bar_minutes)
    reversals = rows[0].pop("reversals_moved", 0)
    report = reconcile(np.array([r["our_points"] for r in rows]), np.array([r["their_points"] for r in rows]), limits)
    report["reversals_closed_early"] = reversals
    if not report["accepted"]:
        raise ImportRefused(
            f"not reconciled: {report['share_within']:.0%} of trades within {limits['max_trade_points']} points "
            f"(needs {limits['min_share_within']:.0%}), total differs by {report['total_diff_points']:+.1f} points",
            report,
        )
    identity = json.dumps([hashlib.sha256(content).hexdigest(), chart_timezone, symbol, data_version, bar_minutes,
                           limits], sort_keys=True)
    import_id = hashlib.sha256(identity.encode()).hexdigest()[:12]
    manifest = {
        "id": import_id, "strategy": PREFIX + import_id, "name": name or source.name,
        "source_sha256": hashlib.sha256(content).hexdigest(), "chart_timezone": chart_timezone,
        "bar_minutes": bar_minutes, "symbol": symbol, "data_version": data_version, "tolerance": limits,
        "reconciliation": report, "created_utc": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "trades": rows,
    }
    path = manifest_path(import_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return {k: v for k, v in manifest.items() if k != "trades"}


class Replayer:
    """The engine strategy of an imported list: a market order on the bar before each entry, and a `close` order
    on the bar before each exit. Trade limit and profit stop are E2's (PassLabPolicy)."""

    def __init__(self, rows: list[dict], contracts: int, max_trades: int | None, profit_stop: float | None,
                 null_seed: int | None = None):
        self.entries = {r["decision_ts_ns"]: r for r in rows}
        self.contracts = contracts
        self.max_trades = _NO_LIMIT if max_trades is None else max_trades
        self.profit_stop = profit_stop
        self.null_seed = null_seed
        self._day = None
        self._day_open = 0.0
        self._orders_today = 0
        self._close: tuple[int, Side] | None = None

    def on_bar(self, state: BarState) -> list[Order]:
        ts = state.bar.ts.value
        if state.trading_day != self._day:
            self._day, self._day_open, self._orders_today = state.trading_day, state.balance, 0
        orders: list[Order] = []
        row = self.entries.get(ts)
        stopped = self.profit_stop is not None and state.balance - self._day_open >= self.profit_stop
        if row is not None and not state.open_positions and self._orders_today < self.max_trades and not stopped:
            sign = row["side"] if self.null_seed is None else null_side(self.null_seed, ts).sign
            side = Side.LONG if sign == 1 else Side.SHORT
            orders.append(Order(ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.MARKET,
                                contracts=self.contracts, reason="import"))
            self._orders_today += 1
            self._close = (row["exit_decision_ts_ns"], side)
        if self._close is not None and ts >= self._close[0]:
            orders.append(Order(ts=state.bar.ts, symbol=state.symbol, side=self._close[1], order_type=OrderType.CLOSE,
                                contracts=self.contracts, reason="import"))
            self._close = None
        return orders


class TradeList(EvalStrategy):
    kind = "trades"
    sizing = "contracts"
    floor = "none"
    dimensions = frozenset({"max_trades", "profit_stop"})
    code_files: ClassVar[tuple[str, ...]] = ("eval_lab/trades.py", "strategy/base.py")

    def __init__(self, import_id: str):
        self.manifest = load_manifest(import_id)
        self.id = PREFIX + import_id

    def params(self) -> dict:
        m = self.manifest
        return {name: m[name] for name in ("id", "source_sha256", "symbol", "data_version", "bar_minutes")}

    def _check(self, symbol: str, data_version: int) -> None:
        if (symbol, data_version) != (self.manifest["symbol"], self.manifest["data_version"]):
            raise ValueError(f"{self.id} was imported on {self.manifest['symbol']} data version "
                             f"{self.manifest['data_version']}, not {symbol} version {data_version}")

    def record_window(self, df, symbol, data_version, first_day, end_ts, ctx):
        from propbt.data.sessions import session_anchor_utc

        self._check(symbol, data_version)
        start = session_anchor_utc(first_day, "globex_reopen", ctx.sessions).value
        rows: dict[str, list] = {name: [] for name in SIGNAL_DTYPES}
        for trade in self.manifest["trades"]:
            if not start <= trade["decision_ts_ns"] < end_ts.value:
                continue
            for name, value in (("ts_ns", trade["decision_ts_ns"]), ("side", trade["side"]), ("kind", KIND_MARKET),
                                ("level", 0.0), ("sl_points", 0.0), ("leg", 0), ("fill_ts_ns", trade["entry_ts_ns"]),
                                ("exit_ts_ns", trade["exit_ts_ns"])):
                rows[name].append(value)
        return signal_arrays(rows)

    def engine_strategy(self, config, symbol, ctx, null_seed):
        return Replayer(self.manifest["trades"], config.contracts, config.max_trades, config.profit_stop, null_seed)
