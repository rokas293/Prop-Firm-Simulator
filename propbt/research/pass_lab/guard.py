"""E2's only door to the bar files (docs/experiments/E2_prereg.md section 2).

Everything in Pass Lab reads bars through `load_in_sample`, which never materialises a row at or
after the in-sample cut. The cut is a TRADING-DAY boundary, not a calendar date: OOS starts on trading
day 2024-10-14, and that day opens at 18:00 ET on Sunday 2024-10-13 (22:00 UTC). Filtering on the
calendar date 2024-10-13 would leak those Sunday-evening bars into in-sample.

This guards E2 only. The app's manual replay and `load_ohlcv` itself are untouched; a global lockbox
guard is E1's job.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import pandas as pd

from propbt.config import SessionsConfig, load_sessions
from propbt.data import versions
from propbt.data.loader import _path_for, validate_schema
from propbt.data.sessions import add_trading_day, session_anchor_utc

OOS_FIRST_TRADING_DAY = dt.date(2024, 10, 14)
HORIZON_TRADING_DAYS = 60


class OutOfSampleRefused(ValueError):
    """E2 was asked for bars at or after the in-sample cut."""


def in_sample_cut(sessions_config: Optional[SessionsConfig] = None) -> pd.Timestamp:
    """The first instant that is NOT in-sample: the open of OOS's first trading day."""
    sessions = sessions_config if sessions_config is not None else load_sessions()
    return session_anchor_utc(OOS_FIRST_TRADING_DAY, "globex_reopen", sessions)


def load_in_sample(
    symbol: str, data_paths: Optional[Dict[str, Path]] = None, data_version: int = 1,
) -> pd.DataFrame:
    """One symbol's in-sample 1-minute bars. Rows at or after the cut are filtered at the parquet
    read, so they are never handed to any E2 code."""
    path = _path_for(symbol, data_paths if data_paths is not None else versions.data_paths(data_version))
    if not path.exists():
        raise FileNotFoundError(f"No data file for {symbol!r} at {path}")
    df = pd.read_parquet(path, filters=[("ts_event", "<", in_sample_cut())])
    validate_schema(df, symbol=symbol)
    if not df.index.is_monotonic_increasing:
        raise ValueError(f"{symbol}: ts_event index is not monotonic increasing")
    assert_in_sample(df)
    return df


def assert_in_sample(df: pd.DataFrame, sessions_config: Optional[SessionsConfig] = None) -> None:
    """Raise if `df` holds any bar at or after the cut. Every engine run E2 starts calls this."""
    if len(df) and df.index[-1] >= in_sample_cut(sessions_config):
        raise OutOfSampleRefused(f"bars up to {df.index[-1]} reach past the in-sample cut")


def trading_days(df: pd.DataFrame, sessions_config: SessionsConfig) -> List[dt.date]:
    """The trading days that have at least one bar, in order. This is the Combine's day calendar: a
    day with bars counts toward the 60-day horizon whether or not the strategy trades on it.

    Computed on wall-clock time, so it does NOT contain the engine's phantom days (below)."""
    ny = df.index.tz_convert(sessions_config.timezone)
    minutes = ny.hour * 60 + ny.minute
    b = sessions_config.trading_day_boundary
    is_next = minutes >= b.reopen_hour * 60 + b.reopen_minute
    is_halt = (minutes >= b.close_hour * 60 + b.close_minute) & ~is_next
    wall = pd.Series(ny.tz_localize(None).normalize())
    days = wall.where(~is_next, wall + pd.Timedelta(days=1))[~is_halt]
    return sorted(set(days.dt.date))


def engine_phantom_days(df: pd.DataFrame, sessions_config: SessionsConfig) -> List[dt.date]:
    """Known engine issue (docs/experiments/E2_prereg.md section 10): `add_trading_day` adds 24 absolute
    hours to a tz-aware midnight, which on a fall-back Sunday lands on 23:00 the SAME date. Bars from
    18:00 to 23:59 ET that Sunday are labelled with the Sunday, a trading day that does not exist.
    E2 replicates this for parity and counts the attempts it touches; it does not fix it."""
    labelled = set(add_trading_day(df[[]], sessions_config)["trading_day"].dropna())
    return sorted(labelled - set(trading_days(df, sessions_config)))


def attempt_start_dates(days: Sequence[dt.date], horizon: int = HORIZON_TRADING_DAYS) -> List[dt.date]:
    """Pre-registered start dates. The first day is dropped: the data opens part-way through it, with
    no prior bar for a fair value. The last `horizon - 1` days are dropped so that every attempt has
    its full window inside in-sample (otherwise it would be censored, or would read OOS)."""
    return list(days[1: len(days) - horizon + 1])


def attempt_window_end(
    days: Sequence[dt.date], start: dt.date, sessions_config: SessionsConfig, horizon: int = HORIZON_TRADING_DAYS,
) -> pd.Timestamp:
    """The exclusive end of an attempt's bars: the open of the trading day after its last one."""
    i = list(days).index(start)
    last = i + horizon - 1
    if last >= len(days):
        raise OutOfSampleRefused(f"a {horizon}-day attempt from {start} does not fit inside in-sample")
    if last + 1 == len(days):
        return in_sample_cut(sessions_config)
    return session_anchor_utc(days[last + 1], "globex_reopen", sessions_config)
