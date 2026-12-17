"""Where, on OUR 1-minute bars, an exported trade's levels were reached (the importer's `level` fill mode).

A TradingView export gives each fill's price and the chart bar it happened in. For a strategy that fills on a level
inside the bar (a stop entry, a stop or a target), the price is neither the bar's open nor its close, so replaying
it at either would trade before the level was reached. Instead, per level:

  1. The price series differ (TradingView's continuous contract against ours; around a roll the gap is tens of
     points), so a PRICE OFFSET is measured per trading day from the export's own levels: a level is consistent
     with an offset when `level - offset` lies inside the range our bars span over TradingView's bar. The day's
     offset is 0 when 0 is consistent with all of the day's levels. A day that 0 cannot explain gets a non-zero
     offset only when a neighbouring day agrees on one (a roll leaves the two series apart for days; one
     unreachable level is not a roll), pooled over the run of such days.
  2. The fill is the FIRST of our minutes inside TradingView's bar whose range reaches `level - offset`. Nothing
     before that minute can fill (no look-ahead), and a level that is never reached is reported unmatched, with
     the reason, never guessed.

What a level means follows the engine's own order semantics (`engine/broker.py`, `eval_lab/sim.py`): an entry is a
STOP at the level (filled at the open when the minute gaps through it, which includes a stop that price had already
crossed when TradingView's bar began: it fills at that bar's open, and the export's price is that open); an exit that is adverse to the entry is
a stop and one that is favourable is a target, both filled at the level. An exit whose level was already reached
BEFORE TradingView's exit bar (a time exit, such as a flat at the session close) cannot be a resting order, so it
is a scripted close at the last minute before that bar.

Pure functions over arrays: no files, no engine.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np
import pandas as pd

ET = "America/New_York"
NS_PER_MINUTE = 60 * 10**9
MAX_GAP_DAYS = 4        # calendar days between two days that corroborate an offset (a weekend in between)

REASON_NO_BARS = "no bars of ours in TradingView's bar"
REASON_OFFSET = "price offset not determined: this day's levels fit no one offset, or no neighbouring day agrees on one"
REASON_LIMIT = "limit-type entry (price was already beyond the level): stop entries only"
REASON_ENTRY_NEVER = "entry level never reached in TradingView's bar"
REASON_EXIT_NEVER = "exit level never reached between the entry and the end of TradingView's exit bar"
REASON_TIME_EXIT = "time exit with no minute left between the entry and TradingView's exit bar"
REASON_OVERLAP = "entry not after the previous trade's exit minute"


@dataclass(frozen=True)
class MinuteBars:
    ts_ns: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray

    def window(self, start_ns: int, end_ns: int) -> tuple[int, int]:
        """Positions [i0, i1) of the minutes opening in [start, end)."""
        return int(np.searchsorted(self.ts_ns, start_ns)), int(np.searchsorted(self.ts_ns, end_ns))


@dataclass(frozen=True)
class Level:
    """One exported price: TradingView's bar [start_ns, end_ns) and the price on its series."""
    start_ns: int
    end_ns: int
    price: float


@dataclass(frozen=True)
class DayOffset:
    value: float | None          # None: the day's levels disagree
    low: float                   # the interval of offsets consistent with every level of the day
    high: float
    levels: int

    @property
    def width(self) -> float:
        return self.high - self.low


def trading_day(ts_ns) -> np.ndarray:
    """The CME trading day of each instant (the day rolls at 18:00 New York), as an ordinal."""
    ts = pd.DatetimeIndex(np.asarray(ts_ns, dtype="int64").astype("datetime64[ns]")).tz_localize("UTC")
    shifted = ts.tz_convert(ET) + pd.Timedelta(hours=6)
    return np.array([d.toordinal() for d in shifted.date], dtype=np.int64)


def level_interval(bars: MinuteBars, level: Level, tick: float) -> tuple[float, float] | None:
    """The offsets `d` for which `level.price - d` lies within our range over the bar, one tick of slack."""
    i0, i1 = bars.window(level.start_ns, level.end_ns)
    if i1 <= i0:
        return None
    lo, hi = float(bars.low[i0:i1].min()), float(bars.high[i0:i1].max())
    return level.price - hi - tick, level.price - lo + tick


def day_offsets(bars: MinuteBars, levels: list[Level], tick: float) -> dict[int, DayOffset]:
    """Per trading day, the offset between TradingView's series and ours."""
    by_day: dict[int, list[tuple[float, float]]] = {}
    days = trading_day([level.start_ns for level in levels]) if levels else []
    for day, level in zip(days, levels, strict=True):
        interval = level_interval(bars, level, tick)
        if interval is not None:
            by_day.setdefault(int(day), []).append(interval)
    out: dict[int, DayOffset] = {}
    away: list[tuple[int, float, float, int]] = []          # days zero cannot explain: (day, low, high, levels)
    for day, intervals in sorted(by_day.items()):
        low, high = max(a for a, _ in intervals), min(b for _, b in intervals)
        if low > high + 1e-9:
            out[day] = DayOffset(None, low, high, len(intervals))
        elif low <= 1e-9 and high >= -1e-9:
            out[day] = DayOffset(0.0, low, high, len(intervals))
        else:
            away.append((day, low, high, len(intervals)))

    def close(run: list[tuple[int, float, float, int]], low: float, high: float) -> None:
        for day, own_low, own_high, n in run:
            if len(run) < 2:
                out[day] = DayOffset(None, own_low, own_high, n)
            else:
                out[day] = DayOffset(float(round((low + high) / 2 / tick) * tick), low, high, n)

    run: list[tuple[int, float, float, int]] = []
    low = high = 0.0
    for item in away:
        day, d_low, d_high, _ = item
        if run and day - run[-1][0] <= MAX_GAP_DAYS and max(low, d_low) <= min(high, d_high) + 1e-9:
            run.append(item)
            low, high = max(low, d_low), min(high, d_high)
            continue
        if run:
            close(run, low, high)
        run, low, high = [item], d_low, d_high
    if run:
        close(run, low, high)
    return out


def reaches(bars: MinuteBars, i0: int, i1: int, price: float, upward: bool) -> int | None:
    """The first position in [i0, i1) whose range reaches `price` from below (`upward`) or above, else None."""
    if i1 <= i0:
        return None
    hit = bars.high[i0:i1] >= price if upward else bars.low[i0:i1] <= price
    first = int(np.argmax(hit))
    return i0 + first if hit[first] else None


def _entry_reach(bars: MinuteBars, i0: int, i1: int, side: int, level: float) -> int | None:
    return reaches(bars, i0, i1, level, upward=side == 1)


def match_trades(bars: MinuteBars, trades: list[dict], tick: float) -> dict:
    """`trades`: dicts with `trade_no`, `side` (+1/-1), `entry` and `exit` (a Level each), sorted by entry.

    Returns `rows` (matched, in order), `unmatched` ([{trade_no, reason}]), `offsets` (by day), and counts."""
    levels = [t[k] for t in trades for k in ("entry", "exit")]
    offsets = day_offsets(bars, levels, tick)

    def offset_at(level: Level) -> float | None:
        day = int(trading_day([level.start_ns])[0])
        found = offsets.get(day)
        return None if found is None else found.value

    rows: list[dict] = []
    unmatched: list[dict] = []
    last_exit = -1
    for trade in trades:
        no, side, e, x = trade["trade_no"], trade["side"], trade["entry"], trade["exit"]

        def reject(reason: str, no=no) -> None:
            unmatched.append({"trade_no": no, "reason": reason})

        d_e, d_x = offset_at(e), offset_at(x)
        if d_e is None or d_x is None:
            # None is "no bars" when the day has no level with bars at all, "disagree" otherwise
            reject(REASON_NO_BARS if (int(trading_day([e.start_ns])[0]) not in offsets
                                       or int(trading_day([x.start_ns])[0]) not in offsets) else REASON_OFFSET)
            continue
        e0, e1 = bars.window(e.start_ns, e.end_ns)
        if e1 <= e0 or e0 == 0:
            reject(REASON_NO_BARS)
            continue
        level_e = e.price - d_e
        # A stop whose level price had already crossed when TradingView's bar began fills at that bar's open, so the
        # exported price IS the open: that is a stop fill too (the engine fills a stop at the open when it gaps).
        at_open = abs(level_e - float(bars.open[e0])) <= tick + 1e-9
        if side * (level_e - float(bars.close[e0 - 1])) <= 0 and not at_open:
            reject(REASON_LIMIT)
            continue
        m = _entry_reach(bars, e0, e1, side, level_e)
        if m is None:
            reject(REASON_ENTRY_NEVER)
            continue
        if m <= last_exit:
            reject(REASON_OVERLAP)
            continue
        open_m = float(bars.open[m])
        fill_e = max(level_e, open_m) if side == 1 else min(level_e, open_m)

        level_x = x.price - d_x
        v0, v1 = bars.window(x.start_ns, x.end_ns)
        if v1 <= v0:
            reject(REASON_NO_BARS)
            continue
        adverse = side * (level_x - level_e) < 0
        hit = reaches(bars, m, v1, level_x, upward=level_x >= level_e)
        if hit is None:
            reject(REASON_EXIT_NEVER)
            continue
        if hit >= v0:
            kind, exit_i, fill_x, decision_x = ("stop" if adverse else "target"), hit, level_x, None
        else:
            exit_i = v0 - 1
            if exit_i < m + 1:
                reject(REASON_TIME_EXIT)
                continue
            kind, fill_x, decision_x = "time", float(bars.close[exit_i]), int(bars.ts_ns[exit_i - 1])
        last_exit = exit_i
        entry_extreme = float(bars.high[m]) if side == 1 else float(bars.low[m])
        rows.append({
            "trade_no": no, "side": side,
            "decision_ts_ns": int(bars.ts_ns[m - 1]), "entry_ts_ns": int(bars.ts_ns[m]),
            "entry_level": level_e, "entry_fill": fill_e, "gapped": bool(side * (open_m - level_e) > 0),
            "exit_kind": kind, "exit_level": level_x if kind != "time" else None,
            "exit_ts_ns": int(bars.ts_ns[exit_i]), "exit_decision_ts_ns": decision_x,
            "exit_fill": fill_x, "same_minute": bool(exit_i == m),
            "our_points": float(side * (fill_x - fill_e)),
            "entry_margin": abs(entry_extreme - level_e),
            "entry_offset": d_e, "exit_offset": d_x,
        })
    counts = Counter(r["exit_kind"] for r in rows)
    return {
        "rows": rows, "unmatched": unmatched, "offsets": offsets,
        "counts": {
            "matched": len(rows), "unmatched": len(unmatched), "gapped": sum(r["gapped"] for r in rows),
            "same_minute": sum(r["same_minute"] for r in rows), "stop": counts["stop"],
            "target": counts["target"], "time": counts["time"],
        },
    }


def lookahead_violations(bars: MinuteBars, rows: list[dict], windows: dict[int, tuple[int, int]]) -> list[str]:
    """Re-derive, from the rows alone, that no fill precedes the minute its level was reached. `windows` maps a
    trade number to TradingView's entry bar [start_ns, end_ns). An empty list means every row holds."""
    bad = []
    index = {int(t): i for i, t in enumerate(bars.ts_ns)}
    for row in rows:
        side, no = row["side"], row["trade_no"]
        m = index.get(row["entry_ts_ns"])
        if m is None:
            bad.append(f"trade {no}: entry minute is not one of our bars")
            continue
        reached = _entry_reach(bars, m, m + 1, side, row["entry_level"]) == m
        if not reached:
            bad.append(f"trade {no}: price had not reached the entry level on the fill minute")
        start, end = windows[no]
        i0, _ = bars.window(start, end)
        if _entry_reach(bars, i0, m, side, row["entry_level"]) is not None:
            bad.append(f"trade {no}: the entry level was already reached before the fill minute")
        if row["exit_kind"] != "time":
            j = index.get(row["exit_ts_ns"])
            up = row["exit_level"] >= row["entry_level"]
            if j is None or j < m or reaches(bars, j, j + 1, row["exit_level"], up) != j:
                bad.append(f"trade {no}: price had not reached the exit level on the exit minute")
            elif reaches(bars, m, j, row["exit_level"], up) is not None:
                bad.append(f"trade {no}: the exit level was already reached before the exit minute")
    return bad
