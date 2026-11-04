"""Run the pre-registered grid on the fast simulator (docs/experiments/E2_prereg.md sections 4 and 6). Resumable: one
file per (instrument, config) under reports/E2/grid/. It prints timings only, never a pass rate.

Usage (repo root):
    python -m propbt.research.pass_lab.run_grid --symbol MNQ --configs 1     # the timing test
    python -m propbt.research.pass_lab.run_grid                              # the whole grid
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np

from propbt.config import load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.research.pass_lab.cache import E2_DIR, load_merged, save_arrays
from propbt.research.pass_lab.fastsim import (
    STATUS_INCOMPLETE, Market, arm_signals, first_per_bar, make_market, make_terms, run_signals, simulate,
)
from propbt.research.pass_lab.freeze import require_frozen
from propbt.research.pass_lab.grid import INSTRUMENTS, NULL_SEEDS, PassLabConfig, all_configs, max_micros, rules_for
from propbt.research.pass_lab.guard import HORIZON_TRADING_DAYS, attempt_start_dates, attempt_window_end, in_sample_cut
from propbt.research.pass_lab.stats import joint_digest, outcome_digest

GRID_DIR = E2_DIR / "grid"
LOCK = E2_DIR / "run_grid.lock"
PROGRESS = E2_DIR / "progress_grid.json"


def config_path(symbol: str, config: PassLabConfig, grid_dir: Path = GRID_DIR) -> Path:
    return grid_dir / symbol / f"{config.id}.npz"


def start_arrays(bars: Dict[str, np.ndarray], sessions) -> Tuple[list, np.ndarray, np.ndarray, np.ndarray]:
    """(start dates, first bars, end bars, the day ordinals), the same windows the engine runs in parity."""
    days = [dt.date.fromordinal(int(d)) for d in np.unique(bars["wall_day"])]
    starts = attempt_start_dates(days)
    ts_ns = bars["ts_ns"]
    first = np.array([np.searchsorted(ts_ns, session_anchor_utc(d, "globex_reopen", sessions).value) for d in starts])
    ends = np.array([np.searchsorted(ts_ns, attempt_window_end(days, d, sessions).value) for d in starts])
    return starts, first, ends, np.array([d.toordinal() for d in days], dtype=np.int32)


def run_config(
    market: Market, wall_day: np.ndarray, signals_by_arm: Dict[str, Dict[str, np.ndarray]], config: PassLabConfig, spec, rules,
    slippage: int, first_bars: np.ndarray, end_bars: np.ndarray, day_ordinals: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Strategy A then each null seed, over every start. Row 0 is A. `end_pos` is the position, in the start
    list, of the attempt's last trading day (a start at position p is trading day p + 1)."""
    terms = make_terms(config, rules, spec, slippage)
    cap = max_micros(rules_for(config, rules))
    seeds = (None, *NULL_SEEDS)
    n_runs, n_starts = len(seeds), len(first_bars)
    out = {
        "status": np.zeros((n_runs, n_starts), dtype=np.int8),
        "end_pos": np.zeros((n_runs, n_starts), dtype=np.int16),
        "n_entries": np.zeros((n_runs, n_starts), dtype=np.int16),
        "events": np.zeros((n_runs, n_starts), dtype=np.int16),
        "balance": np.zeros((n_runs, n_starts), dtype=np.float64),
        "n_cap": np.zeros(n_runs, dtype=np.int64),
        "n_floor": np.zeros(n_runs, dtype=np.int64),
        "n_long": np.zeros(n_runs, dtype=np.int64),
        "by_session": np.zeros((n_runs, 4), dtype=np.int64),
    }
    digests = []
    positions = np.arange(n_starts)
    for r, seed in enumerate(seeds):
        run = run_signals(signals_by_arm[config.session_arm], config, spec, cap, seed)
        result = simulate(market, run, terms, first_bars, end_bars)
        status = result["status"]
        end_bar = result["end_bar"]
        last_day = np.where(
            status == STATUS_INCOMPLETE, positions + HORIZON_TRADING_DAYS - 1,
            np.searchsorted(day_ordinals, wall_day[np.maximum(end_bar, 0)]) - 1,
        )
        fills = result["n_entries"] + result["n_sl"] + result["n_tp"] + result["n_lock"] + result["n_mll"] + result["n_close"]
        out["status"][r] = status
        out["end_pos"][r] = last_day
        out["n_entries"][r] = result["n_entries"]
        out["events"][r] = result["events"]
        out["balance"][r] = result["balance"]
        out["n_cap"][r] = result["n_cap"].sum()
        out["n_floor"][r] = result["n_floor"].sum()
        out["n_long"][r] = result["n_long"].sum()
        out["by_session"][r] = result["by_session"]
        digests.append(outcome_digest(status, last_day, fills, result["balance"]))
    out["joint"] = np.array(joint_digest(digests))
    return out


def _take_lock() -> None:
    if LOCK.exists():
        try:
            import psutil
            old = int(LOCK.read_text().strip())
            if psutil.pid_exists(old) and "run_grid" in " ".join(psutil.Process(old).cmdline()):
                print(f"already running (pid {old}); not starting a second copy", flush=True)
                sys.exit(3)
        except (ValueError, OSError):
            pass
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    LOCK.write_text(str(os.getpid()), encoding="utf-8")


def run(symbols: Tuple[str, ...], limit: Optional[int]) -> None:
    contracts, rules, sessions = load_contracts(), load_prop_rules(), load_sessions()
    slippage = load_execution().slippage_ticks
    configs = all_configs()
    for symbol in symbols:
        t0 = time.time()
        bars, signals = load_merged(symbol)
        market = make_market(bars)
        starts, first_bars, end_bars, day_ordinals = start_arrays(bars, sessions)
        first = first_per_bar(signals)
        by_arm = {arm: arm_signals(first, market.session, arm) for arm in ("first_signal", "ny_only")}
        done = 0
        for n, config in enumerate(configs[:limit] if limit else configs):
            path = config_path(symbol, config)
            if path.exists():
                continue
            arrays = run_config(market, bars["wall_day"], by_arm, config, contracts[symbol], rules, slippage,
                                first_bars, end_bars, day_ordinals)
            save_arrays(path, arrays, compressed=True)
            done += 1
            if done % 10 == 0 or limit:
                elapsed = time.time() - t0
                state = {"updated_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "pid": os.getpid(),
                         "symbol": symbol, "config": n + 1, "configs": len(configs), "done_this_run": done,
                         "seconds_per_config": round(elapsed / done, 3), "state": "running"}
                tmp = PROGRESS.with_suffix(".tmp")
                tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
                tmp.replace(PROGRESS)
                print(json.dumps({k: state[k] for k in ("symbol", "config", "seconds_per_config")}), flush=True)
    PROGRESS.write_text(json.dumps({"state": "finished", "symbols": list(symbols), "limit": limit}), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", choices=INSTRUMENTS, default=None)
    parser.add_argument("--configs", type=int, default=None, help="only the first N configs (the timing test)")
    args = parser.parse_args()
    require_frozen()
    assert in_sample_cut().value > 0
    _take_lock()
    try:
        run((args.symbol,) if args.symbol else INSTRUMENTS, args.configs)
    finally:
        try:
            LOCK.unlink()
        except OSError:
            pass


if __name__ == "__main__":
    main()
