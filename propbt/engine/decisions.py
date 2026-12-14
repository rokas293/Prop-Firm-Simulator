"""Decision records (FXR_V2_SPEC.md section 8, G10b): what the strategy saw at each
decision point and what it did about it -- including the non-trades.

Engine truth. The legs write a record at every decision point (a continuation
attempt at a session open; a break of structure in the mean-reversion leg), and the
stepper completes it from what the broker booked (the fill, a rejection, the exit).
Nothing reads this back: it is a recorder, attached or not, and with none attached
the legs run exactly the code they ran before (the golden reference and the parity
tests pin that). A record is built only from `state.history` (bars <= the decision
bar), so it can be shown the moment the cursor passes that bar and no sooner.

A record is a plain JSON-safe dict:

    id         "<leg>:<unix>:<n>" -- stable across a rebuild of the same run
    kind       "entry" | "skip" | "exit"
    leg        "continuation" | "mean_reversion"
    session    "asia" | "london" | "ny" | None
    trading_day  "YYYY-MM-DD"
    time       unix seconds of the bar it was decided on (the bar's open time; the
               decision is taken on that bar's CLOSE and fills at the next open)
    code       machine reason, e.g. "continuation_entry", "no_clear_spike"
    label      the human line for the marker and the panel
    short      a compact form for a crowded chart
    inputs     [{key, label, value, unit, used}] -- what it saw, in display order
    levels     [{key, label, price, role}] -- prices worth drawing on the chart
    order      {side, contracts, sl_points, tp_points, rr}   (entries)
    execution  None | {status: pending|filled|rejected|cancelled, ...}  (entries)
    exit       {entry_id, exit_type, entry_price, exit_price, points, pnl_usd}  (exits)
    trade_key  "bot:<entry fill unix>" once filled -- how a journaled trade is found
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

import pandas as pd

from propbt.engine.events import FillType

SESSION_NAMES = {"asia": "Asia", "london": "London", "ny": "NY"}

EXIT_LABELS = {
    FillType.TAKE_PROFIT: "Take profit",
    FillType.STOP_LOSS: "Stop loss",
    FillType.DAILY_LOCK_FLATTEN: "Daily loss lock · flattened",
    FillType.MLL_BREACH_FLATTEN: "Max loss limit breached · flattened",
    FillType.SESSION_CLOSE_FLATTEN: "Session close · flattened",
    FillType.MARKET_CLOSE: "Closed at market",
}


def unix(ts: pd.Timestamp) -> int:
    return int(ts.value // 1_000_000_000)


def session_name(session: Optional[str]) -> str:
    return SESSION_NAMES.get(session or "", (session or "").title() or "Off-session")


def fmt_price(p: float) -> str:
    return f"{p:,.2f}"


def fmt_points(p: float) -> str:
    return f"{p:g}"


def inp(key: str, label: str, value: Any, unit: str = "", used: bool = True) -> Dict[str, Any]:
    """One thing the strategy saw. `used` is False for context the rule does not read."""
    if isinstance(value, float):
        value = float(value)
    return {"key": key, "label": label, "value": value, "unit": unit, "used": used}


def level(key: str, label: str, price: float, role: str) -> Dict[str, Any]:
    return {"key": key, "label": label, "price": float(price), "role": role}


class DecisionLog:
    """The records of one run, in the order they were taken."""

    def __init__(self) -> None:
        self.records: List[Dict[str, Any]] = []
        self._by_id: Dict[str, Dict[str, Any]] = {}
        self._seq: Dict[str, int] = {}
        self._dirty: Set[str] = set()
        self._open_entry: Optional[str] = None     # the entry record of the position now open
        self._rejections_seen = 0

    # ---- writing (the legs) ----------------------------------------------------

    def add(self, *, kind: str, leg: str, session: Optional[str], trading_day, ts: pd.Timestamp, code: str,
            label: str, short: str, inputs: List[dict], levels: List[dict],
            order: Optional[dict] = None) -> Dict[str, Any]:
        t = unix(ts)
        base = f"{leg}:{t}"
        n = self._seq.get(base, 0)
        self._seq[base] = n + 1
        rec: Dict[str, Any] = {
            "id": f"{base}:{n}", "kind": kind, "leg": leg, "session": session,
            "trading_day": None if trading_day is None else trading_day.isoformat(),
            "time": t, "code": code, "label": label, "short": short, "inputs": inputs, "levels": levels,
            "order": order, "execution": {"status": "pending"} if kind == "entry" else None,
            "exit": None, "trade_key": None,
        }
        self.records.append(rec)
        self._by_id[rec["id"]] = rec
        self._dirty.add(rec["id"])
        return rec

    # ---- completing them (the stepper) ----------------------------------------

    def observe(self, outcome, rejections) -> None:
        """What the broker did at one processed bar: fills complete entry records and
        write exit records; new rejections mark the entries they refused."""
        bar = outcome.bar
        for f in outcome.fills:
            if f.fill_type is FillType.ENTRY:
                rec = self._pending_entry(unix(f.order_ts) if f.order_ts is not None else None, f.reason)
                if rec is None:
                    continue
                rec["execution"] = {
                    "status": "filled", "time": unix(f.ts), "price": float(f.price),
                    "sl_price": None if f.sl_price is None else float(f.sl_price),
                    "tp_price": None if f.tp_price is None else float(f.tp_price),
                    "contracts": int(f.contracts),
                }
                rec["trade_key"] = f"bot:{unix(f.ts)}"
                self._open_entry = rec["id"]
                self._dirty.add(rec["id"])
            else:
                self._exit(bar, f)
        new = rejections[self._rejections_seen:]
        self._rejections_seen = len(rejections)
        for r in new:
            rec = self._pending_entry(unix(r.order_ts), None)
            if rec is None:
                continue
            rec["execution"] = {"status": "rejected", "time": unix(r.ts), "reason": r.reason}
            self._dirty.add(rec["id"])

    def cancel(self, orders) -> None:
        """Pending orders that were dropped before they filled (Autopilot switched off)."""
        for o in orders:
            rec = self._pending_entry(unix(o.ts), o.reason)
            if rec is not None:
                rec["execution"] = {"status": "cancelled"}
                self._dirty.add(rec["id"])

    def _pending_entry(self, order_time: Optional[int], reason: Optional[str]) -> Optional[Dict[str, Any]]:
        if order_time is None:
            return None
        for rec in self.records:
            if rec["kind"] != "entry" or rec["time"] != order_time:
                continue
            if rec["execution"]["status"] != "pending":
                continue
            if reason is not None and f"{rec['leg']}:{rec['session']}" != reason:
                continue
            return rec
        return None

    def _exit(self, bar, f) -> None:
        entry = self._by_id.get(self._open_entry) if self._open_entry else None
        self._open_entry = None
        t = unix(f.ts)
        sign = 1 if f.side.value == "long" else -1
        entry_price = entry["execution"]["price"] if entry else None
        points = None if entry_price is None else round(sign * (float(f.price) - entry_price), 6)
        pnl = None if f.realized_pnl is None else float(f.realized_pnl) - float(f.commission)
        label = EXIT_LABELS.get(f.fill_type, f.fill_type.value)
        parts = [label]
        if points is not None:
            parts.append(f"{points:+g} pt")
        leg = entry["leg"] if entry else None
        session = entry["session"] if entry else bar.session
        n = self._seq.get(f"exit:{t}", 0)
        self._seq[f"exit:{t}"] = n + 1
        rec = {
            "id": f"exit:{t}:{n}", "kind": "exit", "leg": leg, "session": session,
            "trading_day": None if bar.trading_day is None else bar.trading_day.isoformat(),
            "time": t, "code": f.fill_type.value, "label": " · ".join(parts), "short": " · ".join(parts),
            "inputs": [], "levels": [], "order": None, "execution": None,
            "exit": {
                "entry_id": entry["id"] if entry else None, "exit_type": f.fill_type.value,
                "entry_price": entry_price, "exit_price": float(f.price), "points": points,
                "pnl_usd": pnl,
            },
            "trade_key": entry["trade_key"] if entry else None,
        }
        if entry is not None:
            ex = entry["execution"]
            if ex.get("sl_price") is not None:
                rec["levels"].append(level("sl", "Stop loss", ex["sl_price"], "sl"))
            if ex.get("tp_price") is not None:
                rec["levels"].append(level("tp", "Take profit", ex["tp_price"], "tp"))
        self.records.append(rec)
        self._by_id[rec["id"]] = rec
        self._dirty.add(rec["id"])

    # ---- reading ---------------------------------------------------------------

    def drain_dirty(self) -> List[Dict[str, Any]]:
        """Records created or changed since the last call, in creation order."""
        if not self._dirty:
            return []
        out = [r for r in self.records if r["id"] in self._dirty]
        self._dirty.clear()
        return out

    def counts(self) -> Dict[str, int]:
        out = {"entry": 0, "skip": 0, "exit": 0}
        for r in self.records:
            out[r["kind"]] += 1
        return out
