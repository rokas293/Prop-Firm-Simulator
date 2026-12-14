"""A memory-aware process pool for long local runs, and keeping the machine awake while one runs.

workers = min(cores - 1, available RAM x 0.7 / one worker's measured footprint), at least 1. The footprint is
measured on the first task, not assumed, and read again at every stage. Nothing else on the machine is touched:
when memory is short the job runs fewer workers and says so.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import sys
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor, as_completed

import psutil

MEMORY_SHARE = 0.7
_ES_CONTINUOUS, _ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001


class Stopped(Exception):
    """The run was asked to stop. Finished tasks are kept."""


@contextlib.contextmanager
def keep_awake():
    """Windows: no idle sleep while this process is inside. Nothing to restore: it ends with the process.
    Closing the lid can still suspend the machine; the run then continues when it wakes."""
    if sys.platform != "win32":
        yield
        return
    ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(_ES_CONTINUOUS)


def worker_count(footprint: int, available: int | None = None, cores: int | None = None, limit: int | None = None) -> int:
    available = psutil.virtual_memory().available if available is None else available
    cores = (os.cpu_count() or 1) if cores is None else cores
    n = min(cores - 1, int(available * MEMORY_SHARE // max(footprint, 1)))
    if limit is not None:
        n = min(n, limit)
    return max(n, 1)


def peak_memory() -> int:
    info = psutil.Process().memory_info()
    return int(getattr(info, "peak_wset", info.rss))


def _measured(fn: Callable, args: tuple):
    return fn(*args), peak_memory()


def run_tasks(
    fn: Callable, tasks: Sequence[tuple], on_done: Callable = lambda args, result: None,
    should_stop: Callable[[], bool] = lambda: False, log: Callable[[str], None] = print, limit: int | None = None,
) -> None:
    """`fn(*args)` for every task, in worker processes. `fn` must be a module-level function."""
    tasks = list(tasks)
    if not tasks:
        return
    if should_stop():
        raise Stopped
    with ProcessPoolExecutor(max_workers=1) as trial:
        result, footprint = trial.submit(_measured, fn, tasks[0]).result()
    on_done(tasks[0], result)
    rest = tasks[1:]
    if not rest:
        return
    available = psutil.virtual_memory().available
    n = worker_count(footprint, available, limit=limit)
    log(f"one worker takes {footprint / 1e9:.2f} GB, {available / 1e9:.2f} GB is free: {n} worker(s) "
        f"for {len(rest)} task(s)")
    pool = ProcessPoolExecutor(max_workers=n)
    try:
        futures = {pool.submit(fn, *args): args for args in rest}
        for future in as_completed(futures):
            on_done(futures[future], future.result())
            if should_stop():
                raise Stopped
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
