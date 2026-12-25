"""Serves candlestick bars for /api/bars, reusing propbt's own loader and
resampler (VIZ_SPEC.md: "reuse propbt's loader/resampler for bars") so the
chart always sees exactly the same OHLCV the engine traded on.

Every function takes the data version (propbt/data/versions.py) as a required argument: a stored session
or run reads the bars it was made on, and no caller can mix versions by leaving it out.

Never ships 1.7M+ rows to the browser: if the requested window at the
requested timeframe would exceed `max_points`, steps up a coarser
timeframe (still an honest resample, never an arbitrary row-drop) until it
fits.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np
import pandas as pd

from app.backend import models
from propbt.data import versions
from propbt.data.loader import load_ohlcv
from propbt.data.resample import resample_ohlcv

_RAW_CACHE: Dict[Tuple[str, int], pd.DataFrame] = {}

# Instruments the app refuses to serve although a data file may exist, and why. ZN: the file holds each contract
# until expiry, but ZN's liquidity leaves it weeks earlier, so about a quarter of its days are nearly empty (#47).
UNAVAILABLE = {"ZN": "ZN is not available: its contract rolls are not handled yet"}

# ladder of resample targets to step up through when a window is too wide
_TF_LADDER = ["1min", "5min", "15min", "1h", "4h", "1D"]


class UnknownInstrument(Exception):
    def __init__(self, instrument: str):
        super().__init__(f"unknown instrument {instrument!r}")
        self.instrument = instrument


class InstrumentUnavailable(UnknownInstrument):
    """A known instrument the app does not serve for now. A subclass, so every caller that handles an unknown
    instrument handles this one the same way."""

    def __init__(self, instrument: str):
        Exception.__init__(self, UNAVAILABLE[instrument])
        self.instrument = instrument


class DataVersionNotServed(UnknownInstrument):
    """The instrument has no bars in this data version (not built, or the version does not cover it)."""

    def __init__(self, instrument: str, data_version: int):
        Exception.__init__(self, f"{instrument} has no data version {data_version} here")
        self.instrument = instrument


def _load_raw(instrument: str, data_version: int) -> pd.DataFrame:
    if instrument in UNAVAILABLE:
        raise InstrumentUnavailable(instrument)
    key = (instrument, versions.check_version(data_version))
    if key not in _RAW_CACHE:
        try:
            _RAW_CACHE[key] = load_ohlcv(instrument, data_version=data_version)
        except versions.DataVersionUnavailable:
            raise DataVersionNotServed(instrument, data_version)
        except (KeyError, FileNotFoundError):
            if data_version != 1:
                raise DataVersionNotServed(instrument, data_version)
            raise UnknownInstrument(instrument)
    return _RAW_CACHE[key]


def raw_bars(instrument: str, data_version: int) -> pd.DataFrame:
    """The instrument's whole 1-minute frame (loader schema), cached. Whoever serves a
    replay with it must cut it at the cursor first: nothing here knows about one."""
    return _load_raw(instrument, data_version)


def _to_bar(ts: pd.Timestamp, row: pd.Series) -> models.Bar:
    return models.Bar(
        time=int(ts.value // 1_000_000_000), open=float(row["open"]), high=float(row["high"]),
        low=float(row["low"]), close=float(row["close"]), volume=int(row["volume"]),
    )


def get_instrument_range(instrument: str, data_version: int) -> tuple[int, int]:
    """(min, max) unix-second timestamps of the instrument's loaded bars --
    used by bt_session_service.py to validate a chosen session start_time
    and to pick a Random-start point, without either of those needing to
    know anything about the loader/cache themselves.
    """
    df = _load_raw(instrument, data_version)
    return int(df.index[0].value // 1_000_000_000), int(df.index[-1].value // 1_000_000_000)


def get_bars(
    instrument: str, tf: str, ts_from: int, ts_to: int, max_points: int = 2000, *, data_version: int,
) -> List[models.Bar]:
    df = _load_raw(instrument, data_version)
    start = pd.Timestamp(ts_from, unit="s", tz="UTC")
    end = pd.Timestamp(ts_to, unit="s", tz="UTC")
    window = df.loc[start:end]

    resampled = window if tf == "1min" else resample_ohlcv(window, tf)

    if len(resampled) > max_points:
        start_idx = _TF_LADDER.index(tf) if tf in _TF_LADDER else 0
        for coarser in _TF_LADDER[start_idx + 1:]:
            candidate = resample_ohlcv(window, coarser)
            resampled = candidate
            if len(candidate) <= max_points:
                break

    return [_to_bar(ts, row) for ts, row in resampled.iterrows()]


_TRADING_DAYS_CACHE: Dict[Tuple[str, int], "np.ndarray"] = {}


def get_trading_days(instrument: str, data_version: int) -> "np.ndarray":
    """Sorted array of the instrument's trading days (CME boundary, the engine's
    own `add_trading_day`) that have data -- what "days remaining" counts, so a
    holiday or a data gap is not a day. Computed from every 30th bar (a trading day
    has hundreds, so none is missed) and cached; the full frame takes seconds."""
    key = (instrument, data_version)
    if key not in _TRADING_DAYS_CACHE:
        from propbt.config import load_sessions
        from propbt.data.sessions import add_trading_day

        thin = _load_raw(instrument, data_version).iloc[::30, :0]
        days = add_trading_day(thin, load_sessions())["trading_day"].dropna().unique()
        _TRADING_DAYS_CACHE[key] = np.array(sorted(days), dtype=object)
    return _TRADING_DAYS_CACHE[key]


def last_bar_time_at_or_before(instrument: str, t: int, data_version: int) -> int | None:
    """Open time of the latest 1-minute bar at or before `t`, None before the data."""
    idx = _load_raw(instrument, data_version).index
    pos = idx.searchsorted(pd.Timestamp(t, unit="s", tz="UTC"), side="right") - 1
    return None if pos < 0 else int(idx[pos].value // 1_000_000_000)


def first_bar_time_at_or_after(instrument: str, t: int, data_version: int) -> int | None:
    """Open time of the earliest 1-minute bar at or after `t`, None after the data."""
    idx = _load_raw(instrument, data_version).index
    pos = idx.searchsorted(pd.Timestamp(t, unit="s", tz="UTC"), side="left")
    return None if pos >= len(idx) else int(idx[pos].value // 1_000_000_000)
