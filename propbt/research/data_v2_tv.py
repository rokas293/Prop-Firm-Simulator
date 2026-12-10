"""Check 6 of data version 2 (#47): A1 on version 2 bars against its TradingView screen, IN-SAMPLE only.

Agreement only: which days traded, direction, and whether prices are within a tick. No totals, no profit factor
and no net result of a version 2 run is computed into the output.

The criteria were fixed before version 2 existed:
  exceptions  only days on which our contract differs from TradingView's
  elsewhere   the same trade/no-trade on at least 99.5% of days, direction 100%, every entry within 1 tick
  and         each in-sample expiry Friday now trades
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from propbt.config import load_contracts, load_prop_rules
from propbt.data import rolls
from propbt.research.a1 import limits_off, run_a1
from propbt.research.a1_tv_compare import ALIGNED, agreement, native_frame, tv_frame
from propbt.research.pass_lab.guard import in_sample_cut, load_in_sample
from propbt.research.tv_export import read_trades
from propbt.strategy.opening_range import load_opening_range_config

# TradingView's MNQ1! switches on the Tuesday of expiry week, and on the Monday in June 2024. Measured from the
# export in the #47 investigation (TradingView's own help page says it switches at expiry; its prices do not).
_TV_MONDAY = {(2024, 6)}


def tradingview_switch(delivery: tuple[int, int]) -> dt.date:
    first = dt.date(delivery[0], delivery[1], 1)
    friday = first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14)
    return friday - dt.timedelta(days=4 if delivery in _TV_MONDAY else 3)


def differing_contract_days(calendar: Sequence[rolls.Segment], contracts: Sequence[rolls.Contract]) -> list[dt.date]:
    """Weekdays on which our series and TradingView's are on different contracts."""
    by_symbol = {c.symbol: c for c in contracts}
    out: list[dt.date] = []
    for old, new in itertools.pairwise(calendar):
        theirs = tradingview_switch(by_symbol[old.symbol].delivery)
        low, high = sorted((new.first_trading_day, theirs))
        out += [d for d in pd.bdate_range(low, high).date if d < high]
    return out


def _describe(day: dt.date, ours: pd.DataFrame, theirs: pd.DataFrame, tick: float) -> str:
    a, b = ours[ours["day"] == day], theirs[theirs["day"] == day]
    if not len(a) or not len(b):
        return f"A1 traded {'only on our bars' if len(a) else 'only on TradingView'}"
    a, b = a.iloc[0], b.iloc[0]
    if a["side"] != b["side"]:
        return "A1 traded in opposite directions"
    entry = "within" if abs(a["entry_price"] - b["entry_price"]) <= tick + 1e-9 else "more than"
    out = "within" if abs(a["exit_price"] - b["exit_price"]) <= tick + 1e-9 else "more than"
    return f"same A1 trade direction, entry {entry} 1 tick, exit {out} 1 tick, same exit reason: " \
           f"{'yes' if a['reason'] == b['reason'] else 'no'}"


def check_tradingview(bars_path: Path, calendar, contracts, export: Path, chart_timezone: str):
    """(passed, report lines, {day: one line} for every in-sample day either side traded)."""
    config = load_opening_range_config()
    tick = load_contracts()[config.symbol].tick_size
    bars = load_in_sample(config.symbol, data_paths={config.symbol: bars_path}).loc[config.start: config.end]
    exported = read_trades(export, chart_timezone)
    inside = (exported["entry_ts"] < in_sample_cut()) & exported["entry_ts"].between(bars.index[0], bars.index[-1])
    theirs = tv_frame(exported[inside])
    run = run_a1(bars, dataclasses.replace(config, **ALIGNED), limits_off(load_prop_rules()),
                 roll_schedule=rolls.schedule_from_calendar(calendar))
    ours = native_frame(run.trades)

    first, last = bars.index[0].date(), bars.index[-1].date()
    exceptions = [d for d in differing_contract_days(calendar, contracts) if first <= d <= last]
    rest = [f[~f["day"].isin(exceptions)] for f in (ours, theirs)]
    m = agreement(*rest, tick)
    expiries = [c.last_date for c in contracts if first <= c.last_date <= last and c is not contracts[-1]]
    ours_traded = [d for d in expiries if d in set(ours["day"])]
    theirs_traded = [d for d in expiries if d in set(theirs["day"])]

    criteria = {
        "same trade/no-trade on at least 99.5% of days": m["pct_both"] >= 0.995,
        "direction 100%": m["direction"] == 1.0,
        "every entry within 1 tick": m["entry_within_tick"] == 1.0,
        "each in-sample expiry Friday trades": len(ours_traded) == len(expiries),
    }
    lines = [
        (f"Window {config.start} to {config.end}, cut at the in-sample boundary. A1 with the TradingView script's "
        "timing, loss limits and target off."),
        (f"Exceptions (our contract differs from TradingView's), {len(exceptions)} day(s): "
        f"{', '.join(map(str, exceptions)) or 'none'}"),
        (f"Other days: {m['days_either']} traded on either side, {m['days_both']} on both ({m['pct_both']:.2%}); "
        f"only ours {m['only_a']}, only TradingView {m['only_b']}"),
        (f"Direction the same: {m['direction']:.2%}. Entry within 1 tick: {m['entry_within_tick']:.2%}. "
        f"Exit within 1 tick: {m['exit_within_tick']:.2%}. Exit reason the same: {m['exit_reason']:.2%} "
        "(exits are reported, not a criterion: 1-minute against 5-minute bars)"),
        f"In-sample expiry Fridays: {len(expiries)}; A1 traded on {len(ours_traded)} on our bars and "
        f"{len(theirs_traded)} on TradingView" + (
            f" (no trade on ours: {', '.join(str(d) for d in expiries if d not in ours_traded)})"
            if len(ours_traded) != len(expiries) else ""),
    ]
    days_without = sorted(set(rest[0]["day"]) ^ set(rest[1]["day"]))
    if days_without:
        lines.append(f"Days only one side traded: {', '.join(map(str, days_without))}")
    both = rest[0].merge(rest[1], on="day", suffixes=("_a", "_b"))
    off = both[(both["side_a"] != both["side_b"]) | ((both["entry_price_a"] - both["entry_price_b"]).abs() > tick + 1e-9)]
    if len(off):
        lines.append(f"Days with a different direction or an entry off by more than 1 tick: {', '.join(map(str, off['day']))}")
    lines += [f"{name}: {'pass' if ok else '**FAIL**'}" for name, ok in criteria.items()]
    per_day = {d: _describe(d, ours, theirs, tick) for d in set(ours["day"]) | set(theirs["day"])}
    return all(criteria.values()), lines, per_day
