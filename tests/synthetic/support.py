"""Shared plumbing for running tests on the synthetic market (propbt/data/synthetic.py).

`synthetic_data_dir()` writes the market once per process (a temp dir, removed at exit); `use_synthetic_data()`
points `PROPBT_DATA_DIR` at it for a scope and empties every process-global cache that remembers bars, so a
test never sees the real files' frames (or the other way round) however the suite is ordered.
"""
from __future__ import annotations

import atexit
import contextlib
import functools
import os
import shutil
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from propbt.config import DATA_DIR_ENV
from propbt.data.synthetic import default_spec, write_data_dir


@functools.cache
def synthetic_data_dir(seed: int | None = None) -> Path:
    """The default synthetic market written to a fresh temp dir (once per process and seed)."""
    directory = Path(tempfile.mkdtemp(prefix="propbt_synthetic_"))
    atexit.register(shutil.rmtree, directory, True)
    write_data_dir(directory, default_spec() if seed is None else default_spec(seed))
    return directory


def reset_caches() -> None:
    """Forget every in-process copy of market data. Only modules already imported are touched."""
    mods = sys.modules
    if (m := mods.get("app.backend.services.bar_service")) is not None:
        m._RAW_CACHE.clear()
        m._TRADING_DAYS_CACHE.clear()
    if (m := mods.get("app.backend.services.account_book")) is not None:
        m._BARS_CACHE.clear()
    if (m := mods.get("app.backend.services.manual_analytics")) is not None:
        m._WALK_CACHE.clear()
    if (m := mods.get("app.backend.services.news_service")) is not None:
        m._CACHE.clear()
    if (m := mods.get("tests.engine_golden")) is not None:
        m._ohlcv.cache_clear()
    for name, cached in (("propbt.eval_lab.cache", "bars_frame"), ("propbt.eval_lab.parity", "_setup"),
                         ("propbt.eval_lab.job", "_grid_setup")):
        if (m := mods.get(name)) is not None:
            getattr(m, cached).cache_clear()


@contextlib.contextmanager
def use_synthetic_data(seed: int | None = None) -> Iterator[Path]:
    """`PROPBT_DATA_DIR` -> the synthetic market, caches emptied on the way in and out. A news-path override
    from the environment is dropped for the scope (the synthetic calendar lives in the data dir)."""
    directory = synthetic_data_dir(seed)
    saved = {k: os.environ.get(k) for k in (DATA_DIR_ENV, "PROPBT_NEWS_EVENTS_PATH")}
    os.environ[DATA_DIR_ENV] = str(directory)
    os.environ.pop("PROPBT_NEWS_EVENTS_PATH", None)
    reset_caches()
    try:
        yield directory
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        reset_caches()
