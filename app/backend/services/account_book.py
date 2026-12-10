"""The manual book, as the bot's engine sees it (FXR_V2_SPEC.md section 8, G10c).

A session's human trades live in the browser's sim broker and reach the server as a
journal (closed trades, partial exits) plus the positions it saved with the cursor.
The bot's engine runs on the server, bar by bar. To make one account out of the two,
the engine is handed this `ManualBook` as its `AccountOverlay`: for each bar it says
what the manual side is worth and holds, and the engine's tracker and position cap
judge the sum.

The ordering rule (plan A1, "bot first"). A bot decision at bar `t` is taken on `t`'s
close; a manual market action at cursor `t` fills at that same close, and can reach
the server before OR after the engine has consumed `t` (saves are batched while auto-
play runs). So the only rule that gives the same result however the replay is
stepped is a rule of timestamps, not arrival:

  view(t) uses exits stamped < t (realized), positions entered < t (alive), and the
  price action of bar t itself (an alive position is marked at that bar's adverse
  extreme, the journal's MAE convention). Anything stamped t is seen from bar t+1.

A manual event that arrives stamped before a bar the engine has already consumed
would change a view it already used; `bt_session_service` refuses it (the real UI
never produces one: its stamp is the cursor, which is never behind the engine).

Two reads share this one marking, so they cannot disagree: the engine's tracker (via
`view`) and the verdict walk (via the engine's logged observations); `seed` replays
the manual history from before the bot was switched on into the same tracker.
"""
from __future__ import annotations

import bisect
import datetime as dt
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from app.backend.services import bar_service
from propbt.config import ContractSpec, SessionsConfig, contract_weight
from propbt.data.sessions import trading_day as trading_day_of
from propbt.engine.overlay import OverlayView

_NS = 1_000_000_000
_MINUTE_NS = 60 * _NS


@dataclass
class _Trade:
    key: str
    instrument: str
    sign: int
    entry_ns: int
    entry_price: float
    size: int
    exits: List[Tuple[int, int, float]]     # (time ns, contracts, net pnl), ascending
    end_ns: Optional[int]                   # last exit when closed; None while it is still open
    mae_points: float                       # journaled, used only where there are no bars to mark against


class _Bars:
    """One instrument's 1m bars as numpy (index ns, high, low, close)."""
    __slots__ = ("ns", "high", "low", "close")

    def __init__(self, frame: pd.DataFrame):
        self.ns = frame.index.asi8.astype(np.int64)
        self.high = frame["high"].to_numpy(dtype=float)
        self.low = frame["low"].to_numpy(dtype=float)
        self.close = frame["close"].to_numpy(dtype=float)


_BARS_CACHE: Dict[Tuple[str, int], Tuple[int, _Bars]] = {}


def _bars(symbol: str, data_version: int) -> Optional[_Bars]:
    try:
        frame = bar_service.raw_bars(symbol, data_version)
    except Exception:  # noqa: BLE001 -- an instrument with no data: marked from the journal's MAE
        return None
    hit = _BARS_CACHE.get((symbol, data_version))
    if hit is not None and hit[0] == id(frame):
        return hit[1]
    b = _Bars(frame)
    _BARS_CACHE[(symbol, data_version)] = (id(frame), b)
    return b


def _unix_ns(t: int) -> int:
    return int(t) * _NS


class ManualBook:
    """The session's manual trades and open positions, as an `AccountOverlay`."""

    def __init__(
        self, contracts: Dict[str, ContractSpec], primary: str, micro_weight: float = 1.0, *, data_version: int,
    ):
        self._data_version = data_version        # the session's bars
        self._specs = contracts
        self._primary = primary
        self._micro_weight = micro_weight       # what a micro counts for against the cap (1.0 = a plain count)
        self._trades: List[_Trade] = []
        self._exit_ns: List[int] = []
        self._cum: List[float] = [0.0]

    # ---- building ----------------------------------------------------------------

    def refresh(self, trade_rows: List[dict], positions: List[dict]) -> "ManualBook":
        """Rebuild from the journal's manual rows and the saved open positions."""
        by_key: Dict[str, _Trade] = {}
        for r in trade_rows:
            if r.get("source", "manual") == "bot":
                continue
            key = r.get("trade_key") or f"row:{r['trade_id']}"
            exits = r.get("exits") or []
            if exits:
                legs = sorted(((_unix_ns(e["time"]), int(e["contracts"]), float(e["pnl_usd"])) for e in exits))
            else:
                legs = [(_unix_ns(r["exit_time"]), int(r["size_contracts"]), float(r["pnl_usd"]))]
            size = int(r["size_contracts"])
            closed = sum(c for _, c, _ in legs) >= size
            by_key[key] = _Trade(
                key=key, instrument=r.get("instrument") or self._primary, sign=1 if r["side"] == "long" else -1,
                entry_ns=_unix_ns(r["entry_time"]), entry_price=float(r["entry_price"]), size=size, exits=legs,
                end_ns=legs[-1][0] if closed else None, mae_points=float(r.get("mae_points") or 0.0),
            )
        for p in positions:
            sym = p.get("instrument") or self._primary
            key = p.get("trade_key") or f"pos:{sym}:{p['entry_time']}"
            held = by_key.get(key)
            if held is not None:
                held.end_ns = None                    # still open: its journaled exits are partials
                continue
            size = int(p.get("initial_contracts") or p["contracts"])
            by_key[key] = _Trade(
                key=key, instrument=sym, sign=1 if p["side"] == "long" else -1,
                entry_ns=_unix_ns(p["entry_time"]), entry_price=float(p["entry_price"]), size=size,
                exits=[], end_ns=None, mae_points=0.0,
            )
        self._trades = sorted(by_key.values(), key=lambda x: x.entry_ns)
        flat = sorted((tn, pnl) for x in self._trades for (tn, _, pnl) in x.exits)
        self._exit_ns = [tn for tn, _ in flat]
        cum, acc = [0.0], 0.0
        for _, pnl in flat:
            acc += pnl
            cum.append(acc)
        self._cum = cum
        return self

    @property
    def empty(self) -> bool:
        return not self._trades

    def known_keys(self) -> set:
        return {x.key for x in self._trades}

    # ---- the overlay -------------------------------------------------------------

    def view(self, ts: pd.Timestamp) -> OverlayView:
        t = int(ts.value)
        realized = self._cum[bisect.bisect_left(self._exit_ns, t)]
        worst = best = 0.0
        contracts = 0.0
        for x in self._trades:
            if x.entry_ns >= t:
                break                                  # sorted by entry: the rest are not alive yet
            if x.end_ns is not None and x.end_ns < t:
                continue                               # fully exited before this bar
            n = x.size - sum(c for tn, c, _ in x.exits if tn < t)
            if n <= 0:
                continue
            spec = self._specs[x.instrument]
            contracts += n * contract_weight(spec, self._micro_weight)
            w, b = self._extremes(x, t, n, spec.point_value)
            worst += w
            best += b
        if realized == 0.0 and worst == 0.0 and best == 0.0 and contracts == 0.0:
            return OverlayView()
        return OverlayView(realized=realized, open_pnl=worst, open_pnl_best=best, contracts=contracts)

    def _extremes(self, x: _Trade, t: int, n: int, point_value: float) -> Tuple[float, float]:
        """(worst, best) open P&L of one alive position over the bar that opens at `t`."""
        bars = _bars(x.instrument, self._data_version)
        if bars is None:                               # nothing to mark against: the journal's own MAE
            return -x.mae_points * point_value * n, 0.0
        j = int(np.searchsorted(bars.ns, t, side="right")) - 1
        if j < 0:
            return 0.0, 0.0
        if bars.ns[j] == t:
            adverse, favourable = (bars.low[j], bars.high[j]) if x.sign == 1 else (bars.high[j], bars.low[j])
        else:                                          # a gap in this instrument's bars: where it last was
            adverse = favourable = bars.close[j]
        scale = x.sign * point_value * n
        return float((adverse - x.entry_price) * scale), float((favourable - x.entry_price) * scale)

    # ---- the history from before the bot was on ---------------------------------------

    def seed_observations(
        self, until: pd.Timestamp, start_balance: float, intraday_trailing: bool, sessions: SessionsConfig,
    ) -> List[tuple]:
        """The observations a tracker would have been given if it had watched the manual
        account alone, minute by minute while a position was alive, up to (not including)
        the bar `until`. (ts, trading_day, balance, equity, is_bar_row), ascending."""
        u = int(until.value)
        grid: Dict[int, Optional[dt.date]] = {}          # minute -> trading day to credit it to
        for x in self._trades:
            if x.entry_ns >= u:
                continue
            last = x.end_ns if x.end_ns is not None else u
            bars = _bars(x.instrument, self._data_version)
            if bars is not None:
                lo = int(np.searchsorted(bars.ns, x.entry_ns, side="right"))
                hi = int(np.searchsorted(bars.ns, min(last, u - 1), side="right"))
                for m in bars.ns[lo:hi]:
                    grid.setdefault(int(m), None)
            else:
                grid.setdefault(x.entry_ns + _MINUTE_NS, None)
            for tn, _, _ in x.exits:
                if tn < u:
                    # an exit is realized from the NEXT bar, credited to the day it happened
                    grid[tn + _MINUTE_NS] = trading_day_of(pd.Timestamp(tn, tz="UTC"), sessions)
        out: List[tuple] = []
        for m in sorted(grid):
            ts = pd.Timestamp(m, tz="UTC")
            day = grid[m] if grid[m] is not None else trading_day_of(ts, sessions)
            if day is None:
                continue
            v = self.view(ts)
            bal = start_balance + v.realized
            if intraday_trailing and v.open_pnl_best > 0:
                out.append((ts, day, bal, bal + v.open_pnl_best, False))
            out.append((ts, day, bal, bal + v.open_pnl, True))
        return out
