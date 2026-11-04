"""E2's on-disk arrays: per-month chunks, merged into one bars file and one signals file per instrument.
Everything here was derived from `guard.load_in_sample`. A merged file is refused if it reaches the
in-sample cut, so a bad cache cannot carry OOS bars into the simulator.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict

import numpy as np

from propbt.config import PROJECT_ROOT
from propbt.research.pass_lab.guard import OutOfSampleRefused, in_sample_cut

E2_DIR = PROJECT_ROOT / "reports" / "E2"
CACHE_DIR = E2_DIR / "cache"

Arrays = Dict[str, np.ndarray]


def chunk_path(symbol: str, month: str, cache_dir: Path = CACHE_DIR) -> Path:
    return cache_dir / "chunks" / f"{symbol}_{month}.npz"


def merged_path(symbol: str, kind: str, cache_dir: Path = CACHE_DIR) -> Path:
    return cache_dir / f"{symbol}_{kind}.npz"


def save_arrays(path: Path, arrays: Arrays, compressed: bool = False) -> None:
    """Atomic, so an interrupted run never leaves a half-written file that looks finished."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.npz")
    (np.savez_compressed if compressed else np.savez)(tmp, **arrays)
    tmp.replace(path)


def load_arrays(path: Path) -> Arrays:
    with np.load(path) as data:
        return {name: data[name] for name in data.files}


def load_merged(symbol: str, cache_dir: Path = CACHE_DIR) -> tuple:
    """(bars, signals) for one instrument, refusing anything at or past the in-sample cut."""
    bars = load_arrays(merged_path(symbol, "bars", cache_dir))
    signals = load_arrays(merged_path(symbol, "signals", cache_dir))
    if len(bars["ts_ns"]) and int(bars["ts_ns"][-1]) >= in_sample_cut().value:
        raise OutOfSampleRefused(f"{symbol}: the cached bars reach past the in-sample cut")
    return bars, signals
