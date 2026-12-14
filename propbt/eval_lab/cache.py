"""The recorded signals and bars: one file per month of trading days (so a killed run resumes), then one merged
file. Everything here comes from `guard.load_in_sample`, and a merged file that reaches the in-sample cut is
refused."""
from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path

import numpy as np

from propbt.data.sessions import session_anchor_utc
from propbt.eval_lab import store
from propbt.eval_lab.context import load_context
from propbt.eval_lab.market import BAR_FIELDS
from propbt.eval_lab.strategies import (
    SIGNAL_DTYPES,
    EvalStrategy,
    get_strategy,
    signal_arrays,
)
from propbt.research.pass_lab.cache import load_arrays, save_arrays
from propbt.research.pass_lab.guard import (
    OutOfSampleRefused,
    in_sample_cut,
    load_in_sample,
    trading_days,
)
from propbt.research.pass_lab.run_signals import month_chunks
from propbt.research.pass_lab.signals import bar_chunk

_SIGNAL = "sig_"


@lru_cache(maxsize=2)
def bars_frame(symbol: str, data_version: int):
    """One process's copy of a symbol's in-sample bars."""
    return load_in_sample(symbol, data_version=data_version)


def chunks(symbol: str, data_version: int) -> list[tuple]:
    sessions = load_context().sessions
    return month_chunks(trading_days(bars_frame(symbol, data_version), sessions), sessions)


def record_month(strategy_id: str, symbol: str, data_version: int, month: str, first_day: dt.date, end_ts, path: Path):
    """One month's bars and signals. Runs in a worker process."""
    if path.exists():
        return month
    ctx = load_context()
    strategy = get_strategy(strategy_id)
    df = bars_frame(symbol, data_version)
    start = session_anchor_utc(first_day, "globex_reopen", ctx.sessions)
    signals = strategy.record_window(df, symbol, data_version, first_day, end_ts, ctx)
    arrays = bar_chunk(df, start, end_ts, ctx.sessions)
    arrays.update({_SIGNAL + name: values for name, values in signals.items()})
    save_arrays(path, arrays)
    return month


def missing_months(strategy: EvalStrategy, symbol: str, data_version: int) -> list[tuple]:
    """The `record_month` argument tuples still to run; empty once the merged file exists."""
    directory = store.cache_dir(strategy, symbol, data_version)
    if (directory / "merged.npz").exists():
        return []
    return [
        (strategy.id, symbol, data_version, month, first, end, directory / "chunks" / f"{month}.npz")
        for month, first, end in chunks(symbol, data_version)
        if not (directory / "chunks" / f"{month}.npz").exists()
    ]


def merge(strategy: EvalStrategy, symbol: str, data_version: int) -> Path:
    directory = store.cache_dir(strategy, symbol, data_version)
    path = directory / "merged.npz"
    if path.exists():
        return path
    parts = [load_arrays(directory / "chunks" / f"{month}.npz") for month, _, _ in chunks(symbol, data_version)]
    merged = {name: np.concatenate([p[name] for p in parts]) for name in BAR_FIELDS}
    signals = {name: np.concatenate([p[_SIGNAL + name] for p in parts]) for name in SIGNAL_DTYPES}
    if np.any(np.diff(merged["ts_ns"]) <= 0):
        raise ValueError("bar chunks overlap or are out of order")
    if np.any(np.diff(signals["ts_ns"]) < 0):
        raise ValueError("signal chunks are out of order")
    merged.update({_SIGNAL + name: values for name, values in signals.items()})
    save_arrays(path, merged)
    return path


def load(strategy: EvalStrategy, symbol: str, data_version: int) -> tuple[dict, dict]:
    """(bars, signals), refusing anything at or past the in-sample cut."""
    arrays = load_arrays(store.cache_dir(strategy, symbol, data_version) / "merged.npz")
    bars = {name: arrays[name] for name in BAR_FIELDS}
    if len(bars["ts_ns"]) and int(bars["ts_ns"][-1]) >= in_sample_cut().value:
        raise OutOfSampleRefused(f"{symbol}: the cached bars reach past the in-sample cut")
    signals = signal_arrays({name: arrays[_SIGNAL + name] for name in SIGNAL_DTYPES})
    return bars, signals


def build(strategy: EvalStrategy, symbol: str, data_version: int, progress=lambda done, total: None) -> None:
    """Record and merge in this process (tests; the job runner spreads the months over workers)."""
    todo = missing_months(strategy, symbol, data_version)
    for i, args in enumerate(todo):
        record_month(*args)
        progress(i + 1, len(todo))
    merge(strategy, symbol, data_version)
