"""The regression anchor: the Eval Lab, with session_open on data version 1, must rebuild E2's grid files byte for
byte (docs/experiments/E2_grid_digest.json). It records its own signals with the real engine first, so the
recorder is checked too, and writes under reports/eval_lab/_regression, never into reports/E2.

    python -m propbt.eval_lab e2-regression

The base configs also go into the session_open register: they are configs that were looked at.

It covers the 1,280 base files, the 1,280 placebo files and the 20 cost-stress files. The two gross-R files are a
table computed from the signals without the simulator, so there is nothing for the Eval Lab to reproduce.
"""
from __future__ import annotations

import hashlib
import json
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

from propbt.config import PROJECT_ROOT
from propbt.eval_lab import cache, register, store, workers
from propbt.eval_lab.context import Context, load_context
from propbt.eval_lab.grid import GridSpec, configs, validate
from propbt.eval_lab.market import build_market
from propbt.eval_lab.run import prepare, resolve, rules_for, run_config, start_arrays
from propbt.eval_lab.sim import make_terms, simulate
from propbt.eval_lab.strategies import get_strategy
from propbt.research.pass_lab.cache import load_arrays, save_arrays
from propbt.research.pass_lab.grid import NULL_SEEDS, max_micros
from propbt.research.pass_lab.report_only import (
    STRESS_SLIPPAGE_TICKS,
    placebo_signal_sets,
    stressed_rules,
)

DIGEST_PATH = PROJECT_ROOT / "docs" / "experiments" / "E2_grid_digest.json"
SYMBOLS = ("MNQ", "MES")
DATA_VERSION = 1
HORIZON = 60


def out_dir() -> Path:
    return store.root() / "_regression"


def e2_spec(symbol: str) -> GridSpec:
    """E2's pre-registered grid as an Eval Lab spec."""
    return validate(GridSpec(
        strategy="session_open", symbol=symbol, data_version=DATA_VERSION, risk_usd=(250, 500, 750, 1000, 1500),
        target_r=(1.0, 1.5, 2.0, 3.0), max_trades=(1, 2), profit_stop=(None, 1500.0), dll_on=(True, False),
        consistency=(0.5, 0.55), session_arm=("first_signal", "ny_only"),
    ), get_strategy("session_open"))


@lru_cache(maxsize=1)
def _setup(symbol: str):
    ctx = load_context()
    strategy = get_strategy("session_open")
    bars, signals = cache.load(strategy, symbol, DATA_VERSION)
    holding = _holding(strategy, ctx)
    market = build_market(bars, holding, strategy.blocks_decisions)
    resolved = resolve(signals, market, strategy.first_per_bar)
    _, first_bars, end_bars, day_ordinals = start_arrays(market, ctx.sessions, HORIZON)
    return ctx, strategy, market, resolved, first_bars, end_bars, day_ordinals


def _holding(strategy, ctx: Context):
    from propbt.engine.restrictions import restrictions_for

    return restrictions_for(strategy.prop_rules(ctx.base_rules)).holding


def _base(symbol: str, config, path: Path) -> None:
    ctx, strategy, market, resolved, first_bars, end_bars, days = _setup(symbol)
    arrays = run_config(strategy, market, resolved, config, symbol, ctx, first_bars, end_bars, days,
                        len(NULL_SEEDS), HORIZON)
    keys = ("status", "end_pos", "n_entries", "events", "balance", "n_cap", "n_floor", "n_long", "by_session", "joint")
    save_arrays(path, {name: arrays[name] for name in keys}, compressed=True)


def _placebo(symbol: str, config, path: Path) -> None:
    ctx, strategy, market, resolved, first_bars, end_bars, days = _setup(symbol)
    day_i = np.searchsorted(days, market.wall_day[resolved["bar_i"]])
    spec = ctx.contracts[symbol]
    rules = rules_for(strategy, config, ctx.base_rules)
    terms = make_terms(rules, spec, ctx.slippage_ticks, config.max_trades, config.profit_stop)
    sets = placebo_signal_sets(resolved, market.session, day_i)
    status = np.zeros((len(sets), len(first_bars)), dtype=np.int8)
    for r, one in enumerate(sets):
        run = prepare(strategy, one, market, config, spec, max_micros(rules), None)
        status[r] = simulate(market, run, terms, first_bars, end_bars)["status"]
    save_arrays(path, {"status": status}, compressed=True)


def _stress(symbol: str, config, path: Path) -> None:
    ctx, strategy, market, resolved, first_bars, end_bars, days = _setup(symbol)
    stressed = Context(ctx.contracts, stressed_rules(ctx.base_rules), ctx.sessions, STRESS_SLIPPAGE_TICKS)
    arrays = run_config(strategy, market, resolved, config, symbol, stressed, first_bars, end_bars, days,
                        len(NULL_SEEDS), HORIZON)
    save_arrays(path, {"status": arrays["status"]}, compressed=True)


_KINDS = {"base": _base, "placebo": _placebo, "stress": _stress}


def run_one(kind: str, symbol: str, config, path: Path) -> None:
    if not path.exists():
        _KINDS[kind](symbol, config, path)


def expected() -> dict[tuple[str, str, str], str]:
    """{(kind, symbol, config id): sha256} of the files this run has to reproduce."""
    files = json.loads(DIGEST_PATH.read_text(encoding="utf-8"))["files"]
    out = {}
    for name, digest in files.items():
        parts = name.removeprefix("reports/E2/grid/").split("/")
        if parts[0] == "gross_r":
            continue
        kind, symbol, filename = ("base", *parts) if len(parts) == 2 else parts
        out[(kind, symbol, filename.removesuffix(".npz"))] = digest
    return out


def run(log=print, limit: int | None = None) -> dict:
    """Record, simulate and compare. Returns the summary and writes it to `_regression/summary.json`."""
    t0 = time.time()
    strategy = get_strategy("session_open")
    with workers.keep_awake():
        for symbol in SYMBOLS:
            todo = cache.missing_months(strategy, symbol, DATA_VERSION)
            log(f"{symbol}: {len(todo)} month(s) of signals to record")
            workers.run_tasks(cache.record_month, todo, log=log, limit=limit)
            cache.merge(strategy, symbol, DATA_VERSION)
        directory = out_dir() / store.sim_hash(strategy)
        want = expected()
        by_id = {symbol: {c.id: c for c in configs(e2_spec(symbol))} for symbol in SYMBOLS}
        tasks = [(kind, symbol, by_id[symbol][config_id], directory / kind / symbol / f"{config_id}.npz")
                 for kind, symbol, config_id in sorted(want)]
        todo = [t for t in tasks if not t[3].exists()]
        log(f"{len(todo)} of {len(tasks)} E2 files to rebuild")
        done = [0]

        def on_done(_args, _result):
            done[0] += 1
            if done[0] % 200 == 0:
                log(f"  {done[0]} / {len(todo)}")

        workers.run_tasks(run_one, todo, on_done=on_done, log=log, limit=limit)
    params = store.params_hash(strategy)
    register.add(strategy, [
        register.entry(load_arrays(path), job="e2-regression", params_hash=params, symbol=symbol,
                       data_version=DATA_VERSION, config_id=config.id)
        for kind, symbol, config, path in tasks if kind == "base"
    ])
    different = []
    for (kind, symbol, config_id), digest in sorted(want.items()):
        path = directory / kind / symbol / f"{config_id}.npz"
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            different.append(f"{kind}/{symbol}/{config_id}")
    summary = {
        "digest": DIGEST_PATH.name, "sim_hash": store.sim_hash(strategy), "expected_files": len(want),
        "matching_files": len(want) - len(different), "different": different[:20], "n_different": len(different),
        "seconds": round(time.time() - t0),
    }
    store.write_json(out_dir() / "summary.json", summary)
    log(json.dumps(summary, indent=1))
    return summary
