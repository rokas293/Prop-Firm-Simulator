"""Quarterly contract rolls: build one continuous series from per-contract bars, and say where it switches (#47).

Two series come from the same contract files (`scripts/fetch_contracts.py`):

  hold-to-expiry   data version 1's rule: each contract until the day it stops trading. Used only to prove that
                   a download reproduces the version 1 files.
  volume           data version 2: switch to the next contract at the open of the first trading day whose
                   PREVIOUS trading day saw the next contract trade more than the current one. Never back.
                   Only past volume is read, so the switch was knowable when it happened.

Prices are never adjusted. The switch dates of version 2 are committed in `propbt/config/roll_calendar.yaml`
(symbols and dates only, no market data), so the engine and the app know them without the contract files.

`RollSchedule` is what the engine and the manual replay read: a position may not be carried across a switch,
because the two contracts trade at different prices.
"""
from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import yaml

from propbt.config import CONFIG_DIR
from propbt.data.loader import validate_schema

ET = "America/New_York"
CALENDAR_PATH = CONFIG_DIR / "roll_calendar.yaml"
MONTH_CODES = {"H": 3, "M": 6, "U": 9, "Z": 12}
_CLOSE_HOUR, _REOPEN_HOUR = 17, 18      # ET; propbt/config/sessions.yaml


class RollError(ValueError):
    """The contract files cannot give a series without guessing."""


# ---------------------------------------------------------------------------
# contract files
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Contract:
    symbol: str                 # raw symbol, e.g. MNQU1
    bars: pd.DataFrame          # loader schema, this contract only

    @property
    def delivery(self) -> tuple[int, int]:
        """(year, month). A raw symbol gives one digit of the year; its own bars give the decade."""
        digit, month = int(self.symbol[-1]), MONTH_CODES[self.symbol[-2]]
        first = self.bars.index[0].year
        return first + (digit - first % 10) % 10, month

    @property
    def last_date(self) -> dt.date:
        """UTC date of its last bar: the day it stopped trading, for a contract that has expired."""
        return self.bars.index[-1].date()


def load_contracts_dir(directory: Path) -> list[Contract]:
    """Every `<SYMBOL>.parquet` in one root's folder, in delivery order."""
    contracts = []
    for path in sorted(Path(directory).glob("*.parquet")):
        bars = pd.read_parquet(path)
        validate_schema(bars, symbol=path.stem)
        if not bars.index.is_monotonic_increasing or bars.index.has_duplicates:
            raise RollError(f"{path.name}: timestamps are not strictly increasing")
        contracts.append(Contract(path.stem, bars))
    if not contracts:
        raise FileNotFoundError(f"no contract files in {directory}")
    contracts.sort(key=lambda c: c.delivery)
    for older, newer in itertools.pairwise(contracts):
        year, month = older.delivery
        expected = (year + (month == 12), 3 if month == 12 else month + 3)
        if newer.delivery != expected:
            raise RollError(f"a quarter is missing between {older.symbol} and {newer.symbol}")
    return contracts


# ---------------------------------------------------------------------------
# trading days
# ---------------------------------------------------------------------------

def trading_dates(index: pd.DatetimeIndex) -> pd.Index:
    """The trading day of each bar, on wall-clock ET: 18:00 opens the next date. (Not
    `sessions.add_trading_day`, which labels a fall-back Sunday evening with the Sunday.)"""
    wall = index.tz_convert(ET).tz_localize(None)
    return pd.Index((wall + pd.Timedelta(hours=24 - _REOPEN_HOUR)).date)


def daily_volume(bars: pd.DataFrame) -> pd.Series:
    return pd.Series(bars["volume"].to_numpy("int64"), index=trading_dates(bars.index)).groupby(level=0).sum()


def _et(date: dt.date, hour: int) -> pd.Timestamp:
    return pd.Timestamp(year=date.year, month=date.month, day=date.day, hour=hour, tz=ET).tz_convert("UTC")


def open_of(trading_day: dt.date) -> pd.Timestamp:
    """18:00 ET the evening before: the first instant of a trading day."""
    return _et(trading_day - dt.timedelta(days=1), _REOPEN_HOUR)


def close_before(trading_day: dt.date) -> pd.Timestamp:
    """17:00 ET on the weekday before `trading_day`: when the last session of the old contract ends."""
    day = trading_day - dt.timedelta(days=1)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)
    return _et(day, _CLOSE_HOUR)


# ---------------------------------------------------------------------------
# the calendar
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Segment:
    symbol: str
    first_trading_day: dt.date      # the contract is the series from this day's open


def volume_calendar(contracts: Sequence[Contract]) -> list[Segment]:
    """The volume rule over consecutive contracts. Raises if one never overtakes before its predecessor
    stops trading: the roll is never forced."""
    volumes = [daily_volume(c.bars) for c in contracts]
    segments = [Segment(contracts[0].symbol, trading_dates(contracts[0].bars.index[:1])[0])]
    data_end = max(c.last_date for c in contracts)
    for (old, old_volume), (new, new_volume) in itertools.pairwise(zip(contracts, volumes, strict=True)):
        days = sorted(set(old_volume.index) | set(new_volume.index))
        switch = None
        for previous, day in itertools.pairwise(days):
            if previous < segments[-1].first_trading_day:
                continue
            if new_volume.get(previous, 0) > old_volume.get(previous, 0):
                switch = day
                break
        if switch is None:
            if old.last_date >= data_end:      # the data ends before the roll: the old contract is still front
                break
            raise RollError(f"{new.symbol} never traded more than {old.symbol} before {old.symbol} expired")
        if switch > old.last_date:
            raise RollError(f"{new.symbol} overtakes {old.symbol} only after it expired ({switch})")
        segments.append(Segment(new.symbol, switch))
    return segments


def stitch(contracts: Sequence[Contract], calendar: Sequence[Segment]) -> pd.DataFrame:
    """One series: each segment's contract from its first trading day's open to the next one's."""
    by_symbol = {c.symbol: c for c in contracts}
    ends = [open_of(s.first_trading_day) for s in calendar[1:]]
    pieces = []
    for i, segment in enumerate(calendar):
        bars = by_symbol[segment.symbol].bars
        if i:
            bars = bars[bars.index >= open_of(segment.first_trading_day)]
        if i < len(ends):
            bars = bars[bars.index < ends[i]]
        pieces.append(bars)
    return pd.concat(pieces)


def stitch_hold_to_expiry(contracts: Sequence[Contract]) -> pd.DataFrame:
    """Version 1's rule: a contract is the series through the UTC date of its last bar."""
    pieces, previous = [], None
    for contract in contracts:
        dates = pd.Index(contract.bars.index.date)
        keep = dates <= contract.last_date
        if previous is not None:
            keep &= dates > previous
        pieces.append(contract.bars[keep])
        previous = contract.last_date
    return pd.concat(pieces)


def write_calendar(calendars: Mapping[str, Sequence[Segment]], path: Path = CALENDAR_PATH) -> None:
    lines = [
        "# Data version 2: which contract each root's series is, and from which trading day (#47).",
        "# Generated by `python -m propbt.data.build_v2` from the per-contract files; do not edit by hand.",
        "# The rule is propbt/data/rolls.py::volume_calendar. Symbols and dates only: no market data.",
    ]
    for root, segments in sorted(calendars.items()):
        lines.append(f"{root}:")
        lines += [f"  - {{contract: {s.symbol}, from: {s.first_trading_day.isoformat()}}}" for s in segments]
    path.write_bytes(("\n".join(lines) + "\n").encode("ascii"))    # LF on every platform: the hash is recorded


def read_calendar(path: Path | None = None) -> dict[str, list[Segment]]:
    path = path or CALENDAR_PATH
    if not path.exists():
        raise FileNotFoundError(f"no roll calendar at {path}")
    raw = yaml.safe_load(path.read_text(encoding="ascii"))
    return {root: [Segment(row["contract"], row["from"]) for row in rows] for root, rows in raw.items()}


# ---------------------------------------------------------------------------
# what the engine and the replay need
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RollSwitch:
    close_at: pd.Timestamp      # flat by here: the end of the last session on the old contract
    open_at: pd.Timestamp       # the first instant of the new contract
    from_contract: str
    to_contract: str


@dataclass(frozen=True)
class RollSchedule:
    switches: tuple[RollSwitch, ...]

    def next_after(self, ts: pd.Timestamp) -> RollSwitch | None:
        """The first switch whose new contract has not opened at `ts`."""
        return next((s for s in self.switches if s.open_at > ts), None)


def schedule_from_calendar(calendar: Sequence[Segment]) -> RollSchedule:
    return RollSchedule(tuple(
        RollSwitch(close_before(new.first_trading_day), open_of(new.first_trading_day), old.symbol, new.symbol)
        for old, new in itertools.pairwise(calendar)
    ))
