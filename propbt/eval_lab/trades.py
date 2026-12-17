"""An imported TradingView trade list as a strategy: replayed at fixed contracts (an export carries no stop, so
there is nothing to size risk from).

Two fill modes, chosen by `fill_mode` ("bar", "level" or "auto", which looks at the prices) and recorded in the
manifest:

  bar    for a strategy that trades at bar open and close. PRICES ARE OURS: the entry fills at the open of the entry
         chart bar's first minute, the exit at the close of the exit chart bar's last minute, both on our bars. The
         export's prices are on TradingView's contract series, so they are only used to reconcile.
  level  for a strategy that fills on a level inside the bar (a stop entry, a stop, a target). Each exported level
         is looked for on our 1-minute bars (level_fills.py): the fill is the first minute inside TradingView's bar
         that reaches it, at that level, after a per-day price offset between the two series. A level that is never
         reached is listed as unmatched with its reason, not guessed.

A level-mode trade that cannot be placed on our minutes is NOT dropped: it is kept, flagged "unmatched (TV prices)",
and credited to the account at the prices TradingView exported (run.event_credits), so an import is never better than
its own export. It carries no path inside the trade: a loser's whole loss lands on its entry bar and a winner's profit
on its exit bar, so a winner's drawdown before its exit is not modelled. Too many of them is refused (UNMATCHED_LIMITS).

Reconciliation is per trade and in total, in points of P&L. An import outside tolerance, outside in-sample, without
bars, or with overlapping trades is refused, never trimmed.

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
from propbt.eval_lab.level_fills import (
    Level,
    MinuteBars,
    lookahead_violations,
    match_trades,
)
from propbt.eval_lab.sim import KIND_MARKET, KIND_STOP
from propbt.eval_lab.strategies import (
    NULL_ORDER_REASON,
    SIGNAL_DTYPES,
    EvalStrategy,
    bar_table,
    signal_arrays,
)
from propbt.research.a1_tv_compare import in_roll_week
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
# A level-mode import is refused when more of its trades than this are unmatched, or they carry more of its absolute P&L.
UNMATCHED_LIMITS = {"max_share_of_trades": 0.05, "max_share_of_absolute_pnl": 0.10}
UNMATCHED_FLAG = "unmatched (TV prices)"
UNMATCHED_NOTE = (
    "Unmatched trades are credited at TradingView's exported prices, less our slippage and commission, and carry no "
    "path inside the trade: a loser's whole loss lands on its entry bar, a winner's profit on its exit bar. A "
    "winner's drawdown before its exit is not modelled."
)
_NO_LIMIT = 1_000_000
FILL_MODES = ("auto", "bar", "level")
BAR_MODE_SHARE = 0.90      # auto: a list is "bar" when this share of entries is at our open of the entry bar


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
        out.append({k: v for k, v in manifest.items() if k not in ("trades", "unmatched_trades")})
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


def _refuse_out_of_sample(trades: pd.DataFrame, width: pd.Timedelta) -> None:
    cut = in_sample_cut()
    late = trades[(trades["entry_ts"] + width > cut) | (trades["exit_ts"] + width > cut)]
    if len(late):
        raise OutOfSampleRefused(
            f"{len(late)} trade(s) reach the in-sample cut ({cut}), first: trade {late['trade_no'].iloc[0]}. "
            "Export the in-sample range only."
        )


def _roll_week(ts: pd.Timestamp) -> bool:
    return in_roll_week(ts.tz_convert("America/New_York").date())


def detect_fill_mode(
    trades: pd.DataFrame, bars: pd.DataFrame, index: pd.DatetimeIndex, bar_minutes: int, tick: float,
) -> dict:
    """Which mode the PRICES say (never whether the import would reconcile): a "bar" list enters at the open of
    its chart bar, so almost every entry sits at our open of that bar's first minute. Roll weeks, where the two
    series differ by a contract, are left out unless every trade is in one."""
    width = pd.Timedelta(minutes=bar_minutes)
    first = index.searchsorted(trades["entry_ts"])
    clipped = np.minimum(first, len(index) - 1)
    has_bar = (first < len(index)) & (index.to_numpy()[clipped] < (trades["entry_ts"] + width).to_numpy())
    outside = [k for k, ts in enumerate(trades["entry_ts"]) if has_bar[k] and not _roll_week(ts)]
    used = outside or [k for k in range(len(trades)) if has_bar[k]]
    if not used:       # nothing to judge from: the default mode, whose refusals say what is missing
        return {"mode": "bar", "entries_at_bar_open": None, "threshold": BAR_MODE_SHARE, "trades_looked_at": 0}
    opens = bars["open"].reindex(index).to_numpy()
    near = np.abs(opens[clipped] - trades["entry_price"].to_numpy()) <= tick + 1e-9
    share = float(near[used].mean())
    return {"mode": "bar" if share >= BAR_MODE_SHARE else "level", "entries_at_bar_open": share,
            "threshold": BAR_MODE_SHARE, "trades_looked_at": len(used)}


def resolve_trades(trades: pd.DataFrame, bars: pd.DataFrame, index: pd.DatetimeIndex, bar_minutes: int) -> list[dict]:
    """Each trade's decision, entry and exit bars in OUR data. `index` is the bars the engine walks."""
    if not len(trades):
        raise ImportRefused("the file holds no closed trade")
    width = pd.Timedelta(minutes=bar_minutes)
    _refuse_out_of_sample(trades, width)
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


def resolve_levels(
    trades: pd.DataFrame, bars: pd.DataFrame, index: pd.DatetimeIndex, bar_minutes: int, tick: float,
) -> dict:
    """Level mode: each trade's fills on our minutes (level_fills.match_trades), the matched rows ready to
    replay, and the unmatched trades with their reasons."""
    if not len(trades):
        raise ImportRefused("the file holds no closed trade")
    width = pd.Timedelta(minutes=bar_minutes)
    _refuse_out_of_sample(trades, width)
    trades = trades.sort_values(["entry_ts", "exit_ts"]).reset_index(drop=True)
    for k in range(len(trades) - 1):
        if trades["entry_ts"][k + 1] < trades["exit_ts"][k]:
            raise ImportRefused(f"trades {trades['trade_no'][k]} and {trades['trade_no'][k + 1]} overlap: "
                                "one position at a time is supported")
    ns = index.as_unit("ns").asi8
    frame = bars.reindex(index)
    minute = MinuteBars(ns, frame["open"].to_numpy(), frame["high"].to_numpy(), frame["low"].to_numpy(),
                        frame["close"].to_numpy())
    wide = int(width.value)

    def level(ts: pd.Timestamp, price: float) -> Level:
        start = int(ts.value)
        return Level(start, start + wide, float(price))

    items = [{
        "trade_no": int(row.trade_no), "side": 1 if row.side == "long" else -1,
        "entry": level(row.entry_ts, row.entry_price), "exit": level(row.exit_ts, row.exit_price),
    } for row in trades.itertuples()]
    result = match_trades(minute, items, tick)
    bad = lookahead_violations(minute, result["rows"], {i["trade_no"]: (i["entry"].start_ns, i["entry"].end_ns)
                                                        for i in items})
    if bad:     # the matcher's own invariant; reaching this is a bug, not a property of the export
        raise ImportRefused(f"{len(bad)} fill(s) are not backed by the bars, first: {bad[0]}")
    theirs = {int(r.trade_no): float((1 if r.side == "long" else -1) * (r.exit_price - r.entry_price))
              for r in trades.itertuples()}
    for row in result["rows"]:
        row["their_points"] = theirs[row["trade_no"]]
    by_no = {int(r.trade_no): r for r in trades.itertuples()}
    reasons = {u["trade_no"]: u["reason"] for u in result["unmatched"]}
    priced = []
    for no in sorted(reasons):
        row = by_no[no]
        # the entry bar is the first of ours at or after TradingView's entry bar; the exit bar the last of ours inside
        # TradingView's exit bar (before its end), never before the entry bar
        first = int(np.searchsorted(ns, row.entry_ts.value))
        last = int(np.searchsorted(ns, row.exit_ts.value + wide)) - 1
        if first >= len(ns) or last < 0:
            raise ImportRefused(f"trade {no} is unmatched and has no bar of ours to be credited on")
        priced.append({
            "trade_no": no, "side": 1 if row.side == "long" else -1, "flag": UNMATCHED_FLAG, "reason": reasons[no],
            "entry_price": float(row.entry_price), "exit_price": float(row.exit_price), "points": theirs[no],
            "roll_week": _roll_week(row.entry_ts),
            "entry_ts_ns": int(ns[first]), "exit_ts_ns": int(ns[max(last, first)]),
        })
    result["trades"] = trades
    result["their_points"] = theirs
    result["priced"] = priced
    return result


def reconcile_levels(result: dict, tolerance: dict, tick: float) -> dict:
    """Level mode's reconciliation. An unmatched trade counts as a miss in `share_within` and is carried at
    TradingView's own points in every total (so it can neither help nor hurt a total), and the report states both
    totals: all trades, and matched only. The acceptance numbers are taken OUTSIDE roll weeks (the two series are on
    different contracts there); roll weeks are reported."""
    trades, rows = result["trades"], {r["trade_no"]: r for r in result["rows"]}
    reasons = {u["trade_no"]: u["reason"] for u in result["unmatched"]}
    nos = [int(n) for n in trades["trade_no"]]
    roll = np.array([_roll_week(ts) for ts in trades["entry_ts"]])
    their = np.array([result["their_points"][n] for n in nos])
    ours = np.array([rows[n]["our_points"] if n in rows else np.nan for n in nos])
    matched = np.isfinite(ours)
    carried = np.where(matched, ours, their)          # unmatched trades at TradingView's prices
    within = matched & (np.abs(ours - their) <= tolerance["max_trade_points"] + 1e-9)
    gate = ~roll if (~roll).any() else np.ones(len(nos), dtype=bool)

    def share(mask) -> float | None:
        return float(within[mask].mean()) if mask.any() else None

    def ratio(part: float, whole: float) -> float | None:
        return part / whole if whole else (0.0 if part == 0 else None)

    gross = float(np.abs(their[gate]).sum())
    our_total = float(carried[gate].sum())
    total_diff = our_total - float(their[gate].sum())
    total_share = abs(total_diff) / gross if gross else (0.0 if total_diff == 0 else float("inf"))
    gap = np.abs(ours - their)[matched]
    days = list(result["offsets"].values())
    zero = [d for d in days if d.value == 0.0]
    margins = [r["entry_margin"] for r in result["rows"]]
    unmatched = [{
        "trade_no": n, "day": str(trades["entry_ts"][k].tz_convert("America/New_York").date()),
        "reason": reasons[n], "roll_week": bool(roll[k]), "flag": UNMATCHED_FLAG,
        "points": float(their[k]),
    } for k, n in enumerate(nos) if n in reasons]
    by_reason: dict[str, int] = {}
    for u in unmatched:
        by_reason[u["reason"]] = by_reason.get(u["reason"], 0) + 1
    loose = ~matched
    of_trades = len(unmatched) / len(nos)
    abs_all, abs_unmatched = float(np.abs(their).sum()), float(np.abs(their[loose]).sum())
    of_abs = ratio(abs_unmatched, abs_all)
    net_all, net_unmatched = float(their.sum()), float(their[loose].sum())
    over = []
    if of_trades > UNMATCHED_LIMITS["max_share_of_trades"]:
        over.append(f"{of_trades:.1%} of trades are unmatched (limit {UNMATCHED_LIMITS['max_share_of_trades']:.0%})")
    if of_abs is None or of_abs > UNMATCHED_LIMITS["max_share_of_absolute_pnl"]:
        text = "n/a" if of_abs is None else f"{of_abs:.1%}"
        over.append(f"unmatched trades carry {text} of the absolute P&L "
                    f"(limit {UNMATCHED_LIMITS['max_share_of_absolute_pnl']:.0%})")
    return {
        "mode": "level", "trades": len(nos), "trades_in_gate": int(gate.sum()),
        "share_within": share(gate), "share_within_all": share(np.ones(len(nos), dtype=bool)),
        "share_within_roll_weeks": share(roll),
        "median_abs_points": float(np.median(gap)) if len(gap) else None,
        "max_abs_points": float(gap.max()) if len(gap) else None,
        "our_total_points": our_total, "their_total_points": float(their[gate].sum()), "total_diff_points": total_diff,
        "total_share": None if total_share == float("inf") else total_share,
        "all_trades_our_points": float(carried.sum()), "all_trades_their_points": net_all,
        "totals": {
            "all_trades": {"trades": len(nos), "our_points": float(carried.sum()), "tradingview_points": net_all,
                           "difference_points": float(carried.sum()) - net_all},
            "matched_only": {"trades": int(matched.sum()), "our_points": float(ours[matched].sum()),
                             "tradingview_points": float(their[matched].sum()),
                             "difference_points": float(ours[matched].sum() - their[matched].sum())},
        },
        "unmatched_share": {
            "trades": len(unmatched), "of_trades": of_trades, "absolute_points": abs_unmatched,
            "of_absolute_pnl": of_abs, "net_points": net_unmatched, "of_net_pnl": ratio(net_unmatched, net_all),
            "limits": UNMATCHED_LIMITS, "over_limit": over,
        },
        "unmatched_note": UNMATCHED_NOTE,
        "matched": result["counts"], "unmatched_by_reason": by_reason, "unmatched": unmatched,
        "offsets": {
            "days": len(days), "days_at_zero": len(zero),
            "days_disagreeing": sum(d.value is None for d in days),
            "widest_interval_points": max((d.width for d in days if d.value is not None), default=None),
        },
        "entry_within_one_tick_of_the_minutes_extreme": (
            float(np.mean([m <= tick + 1e-9 for m in margins])) if margins else None),
        "accepted": bool(
            (share(gate) or 0.0) >= tolerance["min_share_within"] and total_share <= tolerance["max_total_share"]
            and not over),
    }


def import_trades(
    source: Path, chart_timezone: str, symbol: str, data_version: int, bar_minutes: int = 1,
    tolerance: dict | None = None, name: str | None = None, fill_mode: str = "auto",
) -> dict:
    """Read, resolve on our bars, reconcile, and store. Returns the manifest (without the trade rows)."""
    from propbt.eval_lab.cache import bars_frame
    from propbt.eval_lab.context import load_context

    if bar_minutes < 1:
        raise ImportRefused("bar_minutes must be at least 1")
    if fill_mode not in FILL_MODES:
        raise ImportRefused(f"fill_mode must be one of {FILL_MODES}, not {fill_mode!r}")
    unknown = sorted(set(tolerance or {}) - set(DEFAULT_TOLERANCE))
    if unknown:
        raise ImportRefused(f"unknown tolerance keys: {unknown}")
    limits = {**DEFAULT_TOLERANCE, **(tolerance or {})}
    source = Path(source)
    content = source.read_bytes()
    trades = read_trades(source, chart_timezone)
    ctx = load_context()
    tick = ctx.contracts[symbol].tick_size
    df = bars_frame(symbol, data_version)
    index = bar_table(df, ctx.sessions)
    evidence = detect_fill_mode(trades, df, index, bar_minutes, tick) if len(trades) else {"mode": "bar"}
    used = evidence["mode"] if fill_mode == "auto" else fill_mode
    priced: list[dict] = []
    if used == "level":
        result = resolve_levels(trades, df, index, bar_minutes, tick)
        rows, priced, report = result["rows"], result["priced"], reconcile_levels(result, limits, tick)
    else:
        rows = resolve_trades(trades, df, index, bar_minutes)
        reversals = rows[0].pop("reversals_moved", 0)
        report = reconcile(np.array([r["our_points"] for r in rows]), np.array([r["their_points"] for r in rows]),
                           limits)
        report["reversals_closed_early"] = reversals
    report["fill_mode_requested"], report["fill_mode_used"], report["mode_evidence"] = fill_mode, used, evidence
    if report.get("unmatched_share", {}).get("over_limit"):
        raise ImportRefused(
            f"too many unmatched trades ({used} fills, requested {fill_mode}): "
            + "; ".join(report["unmatched_share"]["over_limit"]), report,
        )
    if not report["accepted"]:
        share = report["share_within"]
        raise ImportRefused(
            f"not reconciled ({used} fills, requested {fill_mode}): "
            f"{'no trade' if share is None else format(share, '.0%')} within {limits['max_trade_points']} points "
            f"(needs {limits['min_share_within']:.0%}), total differs by {report['total_diff_points']:+.1f} points",
            report,
        )
    identity = [hashlib.sha256(content).hexdigest(), chart_timezone, symbol, data_version, bar_minutes, limits]
    if used == "level":
        identity += ["level", UNMATCHED_LIMITS]       # a bar-mode import keeps the id it always had
    import_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:12]
    manifest = {
        "id": import_id, "strategy": PREFIX + import_id, "name": name or source.name,
        "source_sha256": hashlib.sha256(content).hexdigest(), "chart_timezone": chart_timezone,
        "bar_minutes": bar_minutes, "symbol": symbol, "data_version": data_version, "tolerance": limits,
        "fill_mode": used, "reconciliation": report, "created_utc": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "trades": rows, "unmatched_trades": priced,
    }
    path = manifest_path(import_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return {k: v for k, v in manifest.items() if k not in ("trades", "unmatched_trades")}


class Replayer:
    """The engine strategy of an imported list.

    bar mode:   a market order on the bar before each entry, and a `close` order on the bar before each exit.
    level mode: a STOP order at the entry level on the bar before the minute that reached it (it fills on that
                minute, as the engine always fills a stop), with the exit level as its stop or target price. A
                time exit is a `close` order, as in bar mode.
    Trade limit and profit stop are E2's (PassLabPolicy)."""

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

    def _entry_order(self, state: BarState, row: dict, side: Side) -> Order:
        if "entry_level" not in row:
            return Order(ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.MARKET,
                         contracts=self.contracts, reason="import")
        level, sign = row["entry_level"], side.sign
        stop = target = None
        if row["exit_kind"] == "stop":
            stop = level - sign * abs(level - row["exit_level"])
        elif row["exit_kind"] == "target":
            target = level + sign * abs(row["exit_level"] - level)
        # a coin-flip side trades from the recorded side's trigger, as A1's null does (parity.NullEntryBroker)
        reason = "import" if self.null_seed is None else f"{NULL_ORDER_REASON}{row['side']}"
        return Order(ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.STOP,
                     contracts=self.contracts, limit_price=level, sl_price=stop, tp_price=target, reason=reason)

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
            orders.append(self._entry_order(state, row, side))
            self._orders_today += 1
            scripted = row["exit_kind"] == "time" if "exit_kind" in row else True
            self._close = (row["exit_decision_ts_ns"], side) if scripted else None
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
    code_files: ClassVar[tuple[str, ...]] = ("eval_lab/trades.py", "eval_lab/level_fills.py", "strategy/base.py")

    def __init__(self, import_id: str):
        self.manifest = load_manifest(import_id)
        self.id = PREFIX + import_id

    def params(self) -> dict:
        m = self.manifest
        out = {name: m[name] for name in ("id", "source_sha256", "symbol", "data_version", "bar_minutes")}
        if m.get("fill_mode") == "level":      # a bar-mode import's parameters are what they always were
            out["fill_mode"] = "level"
        return out

    def tv_priced_trades(self) -> list[dict]:
        return self.manifest.get("unmatched_trades", [])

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
            level = "entry_level" in trade
            kind = trade.get("exit_kind")
            gap = abs(trade["entry_level"] - trade["exit_level"]) if level and kind != "time" else 0.0
            for name, value in (
                ("ts_ns", trade["decision_ts_ns"]), ("side", trade["side"]),
                ("kind", KIND_STOP if level else KIND_MARKET), ("level", trade["entry_level"] if level else 0.0),
                ("sl_points", gap if kind == "stop" else 0.0),
                ("tp_points", (gap if kind == "target" else np.inf) if level else np.nan),
                ("leg", 0), ("fill_ts_ns", trade["entry_ts_ns"]),
                ("exit_ts_ns", trade["exit_ts_ns"] if kind in (None, "time") else -1),
            ):
                rows[name].append(value)
        return signal_arrays(rows)

    def engine_strategy(self, config, symbol, ctx, null_seed):
        return Replayer(self.manifest["trades"], config.contracts, config.max_trades, config.profit_stop, null_seed)
