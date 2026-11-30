"""Record the signal cache (docs/experiments/E2_prereg.md section 6). Resumable, one copy at a time.

Usage (repo root):
    python -m propbt.research.pass_lab.run_signals --symbol MNQ --months 1     # the timing test
    python -m propbt.research.pass_lab.run_signals                             # everything, then merge
Detached: reports\\E2\\run_signals.cmd. Status: reports/E2/progress_signals.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from typing import Dict, List, Optional, Tuple

import numpy as np

from propbt.config import load_contracts, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.research.pass_lab.cache import E2_DIR, chunk_path, load_arrays, merged_path, save_arrays
from propbt.research.pass_lab.freeze import cache_is_frozen, require_runner_ready
from propbt.research.pass_lab.grid import INSTRUMENTS
from propbt.research.pass_lab.guard import in_sample_cut, load_in_sample, trading_days
from propbt.research.pass_lab.signals import bar_chunk, merge_chunks, record_signals

LOCK = E2_DIR / "run_signals.lock"
PROGRESS = E2_DIR / "progress_signals.json"


def month_chunks(days: List[dt.date], sessions) -> List[Tuple[str, dt.date, object]]:
    """(YYYY-MM, first trading day, exclusive end) for each month of wall-clock trading days."""
    firsts: Dict[str, dt.date] = {}
    for day in days:
        firsts.setdefault(day.strftime("%Y-%m"), day)
    months = list(firsts.items())
    chunks = []
    for i, (month, first) in enumerate(months):
        end = session_anchor_utc(months[i + 1][1], "globex_reopen", sessions) if i + 1 < len(months) else in_sample_cut(sessions)
        chunks.append((month, first, end))
    return chunks


def _take_lock() -> None:
    if LOCK.exists():
        try:
            import psutil
            old = int(LOCK.read_text().strip())
            if psutil.pid_exists(old) and "run_signals" in " ".join(psutil.Process(old).cmdline()):
                print(f"already running (pid {old}); not starting a second copy", flush=True)
                sys.exit(3)
        except (ValueError, OSError):
            pass
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(str(os.getpid()), encoding="utf-8")


def _progress(state: dict) -> None:
    tmp = PROGRESS.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(PROGRESS)


def run(symbols: Tuple[str, ...], months: Optional[int]) -> None:
    contracts, rules, sessions = load_contracts(), load_prop_rules(), load_sessions()
    done_all = {}
    for symbol in symbols:
        df = load_in_sample(symbol)
        chunks = month_chunks(trading_days(df, sessions), sessions)
        for n, (month, first, end) in enumerate(chunks[:months] if months else chunks):
            path = chunk_path(symbol, month)
            if path.exists():
                continue
            t0 = time.time()
            start = session_anchor_utc(first, "globex_reopen", sessions)
            rows = record_signals(df, symbol, first, end, contracts, rules, sessions)
            arrays = bar_chunk(df, start, end, sessions)
            arrays.update(
                sig_ts_ns=np.array([r[0] for r in rows], dtype=np.int64),
                sig_leg=np.array([r[1] for r in rows], dtype=np.int8),
                sig_side=np.array([r[2] for r in rows], dtype=np.int8),
                sig_sl=np.array([r[3] for r in rows], dtype=np.float64),
            )
            save_arrays(path, arrays)
            secs = time.time() - t0
            print(f"{symbol} {month}: {len(arrays['ts_ns'])} bars, {len(rows)} signals, {secs:.0f}s", flush=True)
            done_all[symbol] = n + 1
            _progress({
                "updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "pid": os.getpid(),
                "symbol": symbol, "month": month, "chunk": n + 1, "chunks": len(chunks), "last_chunk_seconds": round(secs),
                "last_chunk_bars": int(len(arrays["ts_ns"])), "last_chunk_signals": len(rows), "state": "running",
            })
        if months is None:
            merged = [load_arrays(chunk_path(symbol, month)) for month, _, _ in chunks]
            bars, signals = merge_chunks(merged, rules)
            save_arrays(merged_path(symbol, "bars"), bars)
            save_arrays(merged_path(symbol, "signals"), signals)
            print(f"{symbol}: merged {len(bars['ts_ns'])} bars, {len(signals['ts_ns'])} signals", flush=True)
        del df
    _progress({"updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "state": "finished",
               "symbols": list(symbols), "months": months})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", choices=INSTRUMENTS, default=None)
    parser.add_argument("--months", type=int, default=None, help="only the first N months, no merge (the timing test)")
    args = parser.parse_args()
    if cache_is_frozen():
        raise SystemExit("The signal cache is frozen (E2_prereg.md Amendment 2 item 7): re-recording it would change its bytes and stop the grid.")
    require_runner_ready()
    _take_lock()
    try:
        run((args.symbol,) if args.symbol else INSTRUMENTS, args.months)
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
