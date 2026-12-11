"""Build data version 2 from the per-contract files, check it, and write the check report (#47).

    .venv/Scripts/python.exe -m propbt.data.build_v2 --tv-export data/tv_A1_MNQ.xlsx --tv-tz Europe/Dublin

Writes `propbt/config/roll_calendar.yaml` and `docs/data/DATA_V2_CHECK.md` (both committed),
`<data dir>/v2/<ROOT>_1m.parquet`, and `<data dir>/v2/manifest.json` only if every check passes. Without
the manifest nothing serves version 2. The version 1 files are only read.

The check criteria were fixed before the contract files were looked at. The report holds dates, counts,
volume ratios, hashes and pass/fail: no prices and no results, and no volume figure for a lockbox date.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import itertools
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from dateutil.easter import easter

from propbt.config import PROJECT_ROOT, data_dir, load_data_paths
from propbt.data import quality, rolls, versions
from propbt.data.loader import load_ohlcv
from propbt.data.rolls import ET, Contract, Segment

REPORT_PATH = PROJECT_ROOT / "docs" / "data" / "DATA_V2_CHECK.md"
CONDITION_FILE = "dataset_condition.json"
OOS_FIRST_TRADING_DAY = dt.date(2024, 10, 14)     # propbt/research/pass_lab/guard.py
LOCKBOX_FIRST_DAY = dt.date(2026, 1, 15)          # docs/experiments/E2_prereg.md: bar counts and gaps only
RTH_MINUTES = 390                                 # 09:30-16:00 ET
LONG_GAP_MINUTES = 60                             # the proposed exclusion rule
# Named in the download's warnings; used only while the full list has not been fetched.
NAMED_DEGRADED = ("2024-09-18", "2025-09-17", "2025-09-24", "2025-11-28", "2026-03-16")
_ONE_MINUTE = pd.Timedelta(minutes=1)
# What is publicly known about a flagged day (news reports, not a Databento statement).
KNOWN_EVENTS = {
    dt.date(2025, 11, 28): "CME halted Globex overnight after a cooling failure at its data centre, reported as more "
    "than 10 hours ([Insurance Journal](https://www.insurancejournal.com/news/midwest/2025/12/01/849319.htm)); the "
    "missing minutes fit that halt, so they are most likely the market being shut, not lost data",
}


@dataclass
class Check:
    title: str
    passed: bool
    lines: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# the US futures holiday calendar, as far as it shortens a regular session
# ---------------------------------------------------------------------------

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> dt.date:
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _observed(day: dt.date) -> dt.date:
    return day + dt.timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0))


def holidays(year: int) -> dict[dt.date, str]:
    """Weekdays with no regular session or an early close."""
    memorial = _nth_weekday(year, 6, 0, 1) - dt.timedelta(days=7)
    thanksgiving = _nth_weekday(year, 11, 3, 4)
    new_year = dt.date(year, 1, 1)
    out = {
        _nth_weekday(year, 1, 0, 3): "Martin Luther King Day",
        _nth_weekday(year, 2, 0, 3): "Presidents' Day",
        easter(year) - dt.timedelta(days=2): "Good Friday",
        memorial: "Memorial Day",
        _observed(dt.date(year, 7, 4)): "Independence Day",
        _nth_weekday(year, 9, 0, 1): "Labor Day",
        thanksgiving: "Thanksgiving",
        thanksgiving + dt.timedelta(days=1): "day after Thanksgiving",
        _observed(dt.date(year, 12, 25)): "Christmas",
    }
    if new_year.weekday() != 5:                       # a Saturday New Year is not moved to the Friday
        out[_observed(new_year)] = "New Year"
    if year >= 2022:
        out[_observed(dt.date(year, 6, 19))] = "Juneteenth"
    for day, name in ((dt.date(year, 7, 3), "day before Independence Day"), (dt.date(year, 12, 24), "Christmas Eve")):
        if day.weekday() < 5:
            out.setdefault(day, name)
    if year == 2025:
        out[dt.date(2025, 1, 9)] = "national day of mourning"
    return out


def holiday_name(day: dt.date) -> str | None:
    return holidays(day.year).get(day)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _same(a: pd.DataFrame, b: pd.DataFrame) -> tuple[int, int, int]:
    """(only in a, only in b, shared timestamps whose row differs)."""
    shared = a.index.intersection(b.index)
    differing = int((a.loc[shared] != b.loc[shared]).any(axis=1).sum())
    return len(a.index.difference(b.index)), len(b.index.difference(a.index)), differing


def third_friday(year: int, month: int) -> dt.date:
    return _nth_weekday(year, month, 4, 3)


def rth_counts(bars: pd.DataFrame) -> pd.Series:
    et = bars.index.tz_convert(ET)
    minute = et.hour * 60 + et.minute
    inside = (minute >= 9 * 60 + 30) & (minute < 16 * 60)
    return pd.Series(1, index=pd.Index(et[inside].date)).groupby(level=0).size()


def switches(calendar: Sequence[Segment], contracts: Sequence[Contract]):
    """(old contract, new contract, switch trading day) for each roll."""
    by_symbol = {c.symbol: c for c in contracts}
    return [(by_symbol[a.symbol], by_symbol[b.symbol], b.first_trading_day) for a, b in itertools.pairwise(calendar)]


def roll_windows(calendar: Sequence[Segment], contracts: Sequence[Contract]):
    """Where version 2 may differ from version 1: from our switch to version 1's, which is the first bar of
    the next contract after the old one's last day."""
    out = []
    for old, new, day in switches(calendar, contracts):
        later = new.bars.index[pd.Index(new.bars.index.date) > old.last_date]
        out.append((rolls.open_of(day), later[0] if len(later) else new.bars.index[-1] + _ONE_MINUTE, new))
    return out


# ---------------------------------------------------------------------------
# checks 1-5
# ---------------------------------------------------------------------------

def check_reproduces_v1(contracts: dict, v1: dict) -> Check:
    check = Check("1. The download reproduces version 1 (hold-to-expiry stitch, bar for bar)", True)
    for root, files in contracts.items():
        stitched = rolls.stitch_hold_to_expiry(files)
        only_v1, only_new, differing = _same(v1[root], stitched)
        same_types = list(v1[root].dtypes) == list(stitched.dtypes)
        check.passed &= not (only_v1 or only_new or differing) and same_types
        check.lines.append(f"{root}: {len(v1[root]):,} bars; only in v1 {only_v1}, only in the download {only_new}, "
                           f"differing {differing}, column types equal: {'yes' if same_types else 'NO'}")
    return check


def check_outside_windows(v1: dict, v2: dict, contracts: dict, calendars: dict) -> Check:
    check = Check("2. Outside the roll windows, version 2 is identical to version 1", True)
    for root, bars in v2.items():
        windows = roll_windows(calendars[root], contracts[root])
        outside = []
        for frame in (v1[root], bars):
            keep = pd.Series(True, index=frame.index)
            for start, end, _ in windows:
                keep &= (frame.index < start) | (frame.index >= end)
            outside.append(frame[keep.to_numpy()])
        only_v1, only_v2, differing = _same(*outside)
        check.passed &= not (only_v1 or only_v2 or differing)
        check.lines.append(f"{root}: {len(outside[0]):,} bars outside {len(windows)} windows; only in v1 {only_v1}, "
                           f"only in v2 {only_v2}, differing {differing}. Inside the windows: "
                           f"{len(bars) - len(outside[1]):,} v2 bars")
    return check


def check_inside_windows(v2: dict, contracts: dict, calendars: dict) -> Check:
    check = Check("3. Inside the roll windows, every bar is the next contract's source bar", True)
    for root in v2:
        bars = bad = 0
        for start, end, new in roll_windows(calendars[root], contracts[root]):
            ours = v2[root][(v2[root].index >= start) & (v2[root].index < end)]
            source = new.bars[(new.bars.index >= start) & (new.bars.index < end)]
            bad += sum(_same(ours, source))
            bars += len(ours)
        check.passed &= bad == 0
        check.lines.append(f"{root}: {bars:,} bars compared, mismatches {bad}")
    return check


def check_expiry_days(v2: dict, contracts: dict, calendars: dict) -> Check:
    check = Check("4. A full regular session on every expiry day", True)
    for root, bars in v2.items():
        counts = rth_counts(bars)
        full, notes = 0, []
        expiries = [old.last_date for old, _, _ in switches(calendars[root], contracts[root])]
        for (old, _, _), day in zip(switches(calendars[root], contracts[root]), expiries):
            n = int(counts.get(day, 0))
            full += n == RTH_MINUTES
            if n != RTH_MINUTES:
                check.passed = False
                notes.append(f"{root} {day}: {n} of {RTH_MINUTES} regular-session minutes")
            friday = third_friday(*old.delivery)
            if day != friday:
                name = holiday_name(friday)
                check.passed &= name is not None
                notes.append(f"{root} {old.symbol}: last traded {day:%a} {day}, because {friday} is "
                             f"{name or 'NOT a listed holiday'}; that day's holiday session has "
                             f"{int(counts.get(friday, 0))} regular-session minutes in v2")
        check.lines.append(f"{root}: {full} of {len(expiries)} expiry days have all {RTH_MINUTES} minutes")
        check.lines += notes
    return check


def check_series(v2: dict, calendars: dict) -> Check:
    check = Check("5. Switches at trading-day opens, no duplicates, OHLC sound, no short weekday but holidays", True)
    for root, bars in v2.items():
        days = [s.first_trading_day for s in calendars[root][1:]]
        per_year = pd.Series([d.year for d in days]).value_counts().sort_index()
        full_years = [y for y in per_year.index if bars.index[0] < pd.Timestamp(f"{y}-03-01", tz="UTC")
                      and bars.index[-1] > pd.Timestamp(f"{y}-12-31", tz="UTC")]
        four = all(per_year[y] == 4 for y in full_years)
        in_halt = sum(int(((bars.index >= rolls.close_before(d)) & (bars.index < rolls.open_of(d))).sum())
                      for d in days)
        duplicates = int(bars.index.duplicated().sum())
        ordered = bars.index.is_monotonic_increasing
        body_high, body_low = bars[["open", "close"]].max(axis=1), bars[["open", "close"]].min(axis=1)
        unsound = int((bars.isna().any(axis=1) | (bars["high"] < body_high) | (bars["low"] > body_low)
                       | (bars["low"] <= 0) | (bars["volume"] <= 0)).sum())
        counts = rth_counts(bars)
        weekdays = pd.bdate_range(rolls.trading_dates(bars.index[:1])[0], bars.index[-1].tz_convert(ET).date()).date
        short = [d for d in weekdays if int(counts.get(d, 0)) < RTH_MINUTES]
        unexplained = [d for d in short if holiday_name(d) is None]
        check.passed &= four and not in_halt and not duplicates and ordered and not unsound and not unexplained
        check.lines.append(
            f"{root}: switches per year {', '.join(f'{y}: {n}' for y, n in per_year.items())} "
            f"(full years {', '.join(map(str, full_years))} must have 4); bars between the old close and the new open "
            f"{in_halt}; duplicate timestamps {duplicates}; in order: {'yes' if ordered else 'NO'}; unsound bars "
            f"{unsound}; weekdays short of a regular session {len(short)}, of which not a holiday {len(unexplained)}"
            + (f" ({', '.join(map(str, unexplained))})" if unexplained else ""))
    return check


# ---------------------------------------------------------------------------
# calendar tables
# ---------------------------------------------------------------------------

def _trading_days_between(reference: dt.date, day: dt.date) -> int:
    """Signed count of weekdays with a session from `reference` to `day`."""
    low, high = sorted((reference, day))
    days = [d for d in pd.bdate_range(low, high).date if d > low and holiday_name(d) not in ("Good Friday", "Christmas")]
    return len(days) if day >= reference else -len(days)


def calendar_table(calendars: dict, contracts: dict) -> list[str]:
    roots = list(calendars)
    lines = ["| Expiring | " + " | ".join(f"{r} switch | vs CME Monday | vs 8 days" for r in roots) + " | Same day? |",
             "|---|" + "---|" * (3 * len(roots) + 1)]
    rows: dict[tuple, dict] = {}
    for root in roots:
        for old, _, day in switches(calendars[root], contracts[root]):
            rows.setdefault(old.delivery, {})[root] = day
    for delivery, by_root in sorted(rows.items()):
        friday = third_friday(*delivery)
        cells = [f"{delivery[0]}-{delivery[1]:02d}"]
        for root in roots:
            day = by_root.get(root)
            if day is None:
                cells += ["-", "-", "-"]
                continue
            cells += [f"{day:%a} {day}", f"{_trading_days_between(friday - dt.timedelta(days=4), day):+d}",
                      f"{_trading_days_between(friday - dt.timedelta(days=8), day):+d}"]
        cells.append("yes" if len(set(by_root.values())) == 1 else "**no**")
        lines.append("| " + " | ".join(cells) + " |")
    return lines


# ---------------------------------------------------------------------------
# gaps and degraded days
# ---------------------------------------------------------------------------

def long_gaps(bars: pd.DataFrame, minimum: int = LONG_GAP_MINUTES) -> dict[dt.date, int]:
    """Trading days with at least `minimum` consecutive minutes missing between their 18:00 ET open and their
    last bar. An early close is not a gap: nothing follows it that day."""
    days = rolls.trading_dates(bars.index)
    times = bars.index.to_series()
    previous = times.shift()
    first_of_day = pd.Series(days, index=bars.index) != pd.Series(days, index=bars.index).shift()
    open_by_day = {d: rolls.open_of(d) for d in days.unique()}        # once a day, not once a bar
    opens = pd.Series(days.map(open_by_day), index=bars.index)
    since = previous.where(~first_of_day, opens - _ONE_MINUTE)
    missing = ((times - since) / _ONE_MINUTE - 1).clip(lower=0)
    worst = pd.Series(missing.to_numpy(), index=days).groupby(level=0).max()
    first_day = days[0]
    return {d: int(n) for d, n in worst.items() if n >= minimum and d != first_day}


def _scheduled_minutes(date: dt.date) -> pd.DatetimeIndex:
    """Every minute of a UTC date on which CME equity futures are normally open."""
    minutes = pd.date_range(pd.Timestamp(date, tz="UTC"), periods=1440, freq="1min")
    et = minutes.tz_convert(ET)
    weekday, hour = et.weekday, et.hour
    closed = ((hour == 17) | (weekday == 5) | ((weekday == 4) & (hour >= 17)) | ((weekday == 6) & (hour < 18)))
    return minutes[~closed]


def _longest_run(minutes: pd.DatetimeIndex) -> int:
    if not len(minutes):
        return 0
    series = minutes.to_series()
    return int(series.groupby((series.diff() != _ONE_MINUTE).cumsum()).size().max())


def utc_volume(frames: Sequence[pd.DataFrame]) -> pd.Series:
    """Volume per UTC date, summed over the frames."""
    total = pd.concat([f["volume"].astype("int64") for f in frames])
    return total.groupby(total.index.floor("1D")).sum()


def _against_peers(volume: pd.Series, date: dt.date, excluded: set) -> int | None:
    """Percent of the median of the same weekday in the four weeks either side."""
    days = [date + dt.timedelta(weeks=w) for w in range(-4, 5) if w]
    peers = [volume.get(pd.Timestamp(d, tz="UTC")) for d in days
             if d < LOCKBOX_FIRST_DAY and d not in excluded and holiday_name(d) is None]
    peers = [p for p in peers if p]
    today = volume.get(pd.Timestamp(date, tz="UTC"), 0)
    return round(100 * today / pd.Series(peers).median()) if peers else None


def day_facts(date: dt.date, bars: pd.DataFrame, v1: pd.DataFrame) -> dict:
    start = pd.Timestamp(date, tz="UTC")
    end = start + pd.Timedelta(days=1)
    ours = bars[(bars.index >= start) & (bars.index < end)]
    old = v1[(v1.index >= start) & (v1.index < end)]
    expected = _scheduled_minutes(date)
    missing = expected.difference(ours.index)
    rth = rth_counts(ours).get(date, 0) if date.weekday() < 5 else None
    return {
        "bars": len(ours), "expected": len(expected), "longest": _longest_run(missing), "v1_bars": len(old),
        "rth": None if rth is None else int(rth), "differs_from_v1": sum(_same(old, ours)),
    }


def load_degraded(path: Path) -> tuple[list[tuple[dt.date, str]], bool]:
    """(date, condition) for every day Databento does not call available, and whether the list is complete."""
    if path.exists():
        days = json.loads(path.read_text(encoding="utf-8"))["days"]
        return [(dt.date.fromisoformat(d["date"]), d["condition"]) for d in days if d["condition"] != "available"], True
    return [(dt.date.fromisoformat(d), "degraded (named in the download warnings)") for d in NAMED_DEGRADED], False


def sample_of(date: dt.date) -> str:
    if date < OOS_FIRST_TRADING_DAY:
        return "in-sample"
    return "out of sample" if date < LOCKBOX_FIRST_DAY else "lockbox"


def roll_role(date: dt.date, calendar: Sequence[Segment], contracts: Sequence[Contract]) -> list[str]:
    """Whether a day decided a switch (signal) or was the first day on the new contract. For a lockbox date this
    is read from the calendar's dates alone: no volume."""
    out = []
    if date >= LOCKBOX_FIRST_DAY:
        for new in calendar[1:]:
            if date == new.first_trading_day:
                out.append(f"first day on {new.symbol}")
            if date == rolls.close_before(new.first_trading_day).date():
                out.append(f"the trading day before the switch to {new.symbol}")
        return out
    volumes = {c.symbol: rolls.daily_volume(c.bars) for c in contracts}
    for old, new, day in switches(calendar, contracts):
        both = volumes[old.symbol].index.intersection(volumes[new.symbol].index)
        before = [d for d in both if d < day]
        if date == day:
            out.append(f"first day on {new.symbol}")
        if before and date == max(before):
            ratio = volumes[new.symbol][date] / volumes[old.symbol][date]
            out.append(f"signal day for {new.symbol} (next/current volume {ratio:.3f})")
        elif before and 0 <= (day - date).days <= 3 and date < day and date in both:
            ratio = volumes[new.symbol][date] / volumes[old.symbol][date]
            out.append(f"not yet crossed (next/current volume {ratio:.3f}, switch {day})")
    return out


def degraded_section(condition_path: Path, v1: dict, v2: dict, contracts: dict, calendars: dict,
                     tv_days: dict) -> list[str]:
    degraded, complete = load_degraded(condition_path)
    flagged = {d for d, _ in degraded}
    lines = ["## Degraded days", "",
             ("Databento's definition of degraded: \"the data is available, but there may be missing data or other "
             "correctness issues\". Its days are UTC dates. Version 1 and version 2 come from the same Databento "
             "data, so comparing them cannot reveal a vendor fault; it only shows where the roll changed the "
             "contract."), ""]
    if complete:
        lines.append(f"Full list from `metadata.get_dataset_condition`: {len(degraded)} day(s) not available.")
    else:
        lines += [("**The full list is missing.** `get_dataset_condition` needs the API key, which only you use. "
                  "Below are the five weekdays you named; the Sundays are not listed. To complete this report:"), "",
                  "```", ".venv\\Scripts\\python.exe scripts\\fetch_dataset_condition.py",
                  (".venv\\Scripts\\python.exe -m propbt.data.build_v2 --tv-export data\\tv_A1_MNQ.xlsx "
                  "--tv-tz Europe/Dublin"), "```"]
    series_volume = {r: utc_volume([v2[r]]) for r in v2}
    all_volume = {r: utc_volume([c.bars for c in contracts[r]]) for r in v2}
    lines += ["", ("| UTC date | Sample | Root | v2 bars / scheduled | v1 bars | rows differing from v1 | longest gap, min "
              "| regular session, min | volume %, v2 series | volume %, all contracts |"),
              "|---|---|---|---|---|---|---|---|---|---|"]
    for date, condition in degraded:
        sample = sample_of(date)
        for root, bars in v2.items():
            f = day_facts(date, bars, v1[root])
            percents = [None, None] if date >= LOCKBOX_FIRST_DAY else [
                _against_peers(v, date, flagged) for v in (series_volume[root], all_volume[root])]
            lines.append("| " + " | ".join(str(c) for c in (
                f"{date:%a} {date}" + ("" if condition.startswith("degraded") else f" ({condition})"), sample, root,
                f"{f['bars']} / {f['expected']}", f["v1_bars"], f["differs_from_v1"], f["longest"],
                "-" if f["rth"] is None else f["rth"],
                *("-" if n is None else f"{n}%" for n in percents))) + " |")
    lines += ["", ("- \"Scheduled\" is every minute the market is normally open on that UTC date. A holiday session is "
              "shorter and thinner for that reason."),
              "- Rows differing from v1 mean the day is inside a roll window, where v2 is on the next contract.",
              ("- Volume % is against the median of the same weekday in the four weeks either side. In a roll week the "
              "series holds one of two contracts, so \"all contracts\" is the fairer figure."),
              f"- Lockbox dates (from {LOCKBOX_FIRST_DAY}) show bar counts and gaps only, no volume figures.",
              "- Odd bars: check 5 found no unsound, zero-volume or duplicate bar anywhere in v2, these days included.",
              "", "### Each degraded weekday", ""]
    for date, _ in degraded:
        if date.weekday() > 4:
            continue
        notes = []
        if holiday_name(date):
            notes.append(f"{holiday_name(date)} (early close or closed)")
        if date in KNOWN_EVENTS:
            notes.append(KNOWN_EVENTS[date])
        for root in v2:
            notes += [f"{root}: {note}" for note in roll_role(date, calendars[root], contracts[root])]
        if date >= OOS_FIRST_TRADING_DAY:
            notes.append(f"TradingView: not compared ({sample_of(date)})")
        else:
            notes.append(f"TradingView: {tv_days.get(date, 'no A1 trade on either side, nothing to compare')}")
        lines.append(f"- **{date}**: " + "; ".join(notes) + ".")
    return lines


def policy_section(v2: dict, condition_path: Path) -> list[str]:
    degraded = {d for d, _ in load_degraded(condition_path)[0]}
    gaps = {root: long_gaps(bars) for root, bars in v2.items()}
    lines = [f"## Gaps of {LONG_GAP_MINUTES} minutes or more, whole range (degraded or not)", "",
             "Every trading day of v2, from its 18:00 ET open (Sunday evenings included) to its last bar.", ""]
    days = sorted(set().union(*gaps.values()))
    if not days:
        lines.append("None.")
    else:
        lines += ["| Trading day | " + " | ".join(f"{r} missing" for r in gaps) + " | Holiday | Databento flag | Sample |",
                  "|---|" + "---|" * (len(gaps) + 3)]
        for d in days:
            flag = "yes" if d in degraded or d - dt.timedelta(days=1) in degraded else "not on the list used here"
            lines.append("| " + " | ".join(
                [f"{d:%a} {d}", *(str(gaps[r].get(d, "-")) for r in gaps), holiday_name(d) or "-", flag,
                 sample_of(d)]) + " |")
    lines += [
        "", "## Policy (approved 2026-12-10)", "",
        "1. **Never edit or delete bars.** Version 2 stays exactly what the source gives.",
        ("2. **Flag every degraded date**: commit the list (dates and condition only), and have research reports "
        "count how many trades fall on flagged days."),
        (f"3. **Exclude from research only a trading day with {LONG_GAP_MINUTES} or more consecutive minutes "
        "missing** (the table above): no new entries that day, and its overnight levels are not used. The rule "
        "reads only the bars' timestamps, so it can be fixed now, before any version 2 result exists."),
        "4. Do not exclude a day for the flag alone: that would drop FOMC days, which are real trading days.",
        "5. Keep the committed roll calendar as built, even where a flagged day decided a switch.",
        "6. The flags are committed in `propbt/config/data_days.yaml` (`propbt/data/quality.py`).",
    ]
    return lines


# ---------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------

def data_days(condition_path: Path, v2: dict) -> quality.DataDays | None:
    """The flags to commit, or None while the full degraded list has not been fetched."""
    degraded, complete = load_degraded(condition_path)
    if not complete:
        return None
    gaps: dict[dt.date, int] = {}
    for bars in v2.values():
        for day, minutes in long_gaps(bars).items():
            gaps[day] = max(minutes, gaps.get(day, 0))
    return quality.DataDays(degraded=frozenset(d for d, _ in degraded), excluded=gaps)


def build(tv_export: Path | None, tv_tz: str | None, report_path: Path = REPORT_PATH,
          calendar_path: Path = rolls.CALENDAR_PATH, days_path: Path | None = None) -> bool:
    roots = versions.V2_ROOTS
    contract_dirs = {r: data_dir() / "contracts" / r for r in roots}
    contracts = {r: rolls.load_contracts_dir(contract_dirs[r]) for r in roots}
    v1_paths = load_data_paths()
    v1 = {r: load_ohlcv(r, data_paths=v1_paths) for r in roots}

    first = check_reproduces_v1(contracts, v1)
    if not first.passed:
        raise SystemExit("\n".join([f"STOP: {first.title} FAILED; nothing was built.", *first.lines]))

    calendars = {r: rolls.volume_calendar(contracts[r]) for r in roots}
    rolls.write_calendar(calendars, calendar_path)
    out = versions.v2_dir()
    out.mkdir(parents=True, exist_ok=True)
    (out / versions.MANIFEST).unlink(missing_ok=True)       # no manifest until this build's checks pass
    files = {r: out / f"{r}_1m.parquet" for r in roots}
    for root in roots:
        rolls.stitch(contracts[root], calendars[root]).to_parquet(files[root])
    v2 = {r: load_ohlcv(r, data_paths=files) for r in roots}

    checks = [first, check_outside_windows(v1, v2, contracts, calendars),
              check_inside_windows(v2, contracts, calendars), check_expiry_days(v2, contracts, calendars),
              check_series(v2, calendars)]
    tv_days: dict = {}
    if tv_export is None:
        checks.append(Check("6. TradingView comparison", False, ["not run: no export given"]))
    else:
        from propbt.research.data_v2_tv import check_tradingview

        passed, lines, tv_days = check_tradingview(
            files["MNQ"], calendars["MNQ"], contracts["MNQ"], tv_export, tv_tz)
        checks.append(Check("6. TradingView comparison (in-sample, MNQ)", passed, lines))

    passed = all(c.passed for c in checks)
    hashes = {
        "roll_calendar.yaml": _sha256(calendar_path),
        **{f"v1 {r}": _sha256(v1_paths[r]) for r in roots},
        **{f"v2 {r}": _sha256(files[r]) for r in roots},
    }
    if passed:
        manifest = {
            "data_version": 2,
            "rule": "volume roll, propbt/data/rolls.py::volume_calendar; unadjusted",
            "hashes": hashes,
            "sources": {r: {p.stem: _sha256(p) for p in sorted(contract_dirs[r].glob("*.parquet"))} for r in roots},
            "rows": {r: len(v2[r]) for r in roots},
            "checks": {c.title: c.passed for c in checks},
        }
        (out / versions.MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    condition_path = data_dir() / "contracts" / CONDITION_FILE
    failed = [c.title.split(".")[0] for c in checks if not c.passed]
    report = [
        "# Data version 2: check report (#47)", "",
        ("Generated by `python -m propbt.data.build_v2`. Dates, counts, volume ratios, hashes and pass/fail only: no "
        "prices and no results, and no volume figure for a lockbox date. Version 2 is not the default."), "",
        f"**{'All checks pass' if passed else 'FAILED: check ' + ', '.join(failed)}.** "
        + ("`v2/manifest.json` was written, so version 2 can be asked for." if passed
           else "No manifest was written, so version 2 cannot be asked for."), "",
        "| Check | Result |", "|---|---|",
        *[f"| {c.title} | {'pass' if c.passed else '**FAIL**'} |" for c in checks], "",
    ]
    for c in checks:
        report += [f"## {c.title}", "", *[f"- {line}" for line in c.lines], ""]
    report += [
        "## Roll calendar", "",
        ("\"vs CME Monday\" and \"vs 8 days\" are trading days from the Monday before the third Friday, and from 8 "
        "calendar days before it, to our switch (+ = ours is later). I could not load CME's own roll page; the "
        "Monday comes from search results quoting it, and the 8 days is your figure."), "",
        *calendar_table(calendars, contracts), "",
        *degraded_section(condition_path, v1, v2, contracts, calendars, tv_days), "",
        *policy_section(v2, condition_path), "",
        "## Hashes (SHA-256)", "", *[f"- {name}: `{value}`" for name, value in hashes.items()], "",
    ]
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_bytes("\n".join(report).encode("utf-8"))
    days = data_days(condition_path, v2)
    if days is not None:
        quality.write_data_days(days, days_path)
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--tv-export", type=Path, help="the TradingView Strategy Tester export of A1")
    parser.add_argument("--tv-tz", help="that chart's timezone, e.g. Europe/Dublin")
    args = parser.parse_args(argv)
    if args.tv_export is not None and not args.tv_tz:
        parser.error("--tv-export needs --tv-tz")
    passed = build(args.tv_export, args.tv_tz)
    print(f"{'All checks pass' if passed else 'Some checks FAILED'}. Report: {REPORT_PATH}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
