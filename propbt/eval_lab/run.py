"""One config over every start date: the strategy, then each random-entry seed."""
from __future__ import annotations

import dataclasses
import datetime as dt
import math

import numpy as np

from propbt.config import ContractSpec, PropRulesConfig, SessionsConfig
from propbt.data.sessions import session_anchor_utc
from propbt.eval_lab.context import Context
from propbt.eval_lab.grid import Config
from propbt.eval_lab.sim import (
    FILL_COUNTS,
    NO_EXIT,
    STATUS_INCOMPLETE,
    Market,
    SignalArrays,
    make_terms,
    simulate,
)
from propbt.eval_lab.strategies import EvalStrategy
from propbt.research.pass_lab.fastsim import SESSION_NY, null_sides
from propbt.research.pass_lab.grid import max_micros
from propbt.research.pass_lab.guard import attempt_start_dates, attempt_window_end
from propbt.research.pass_lab.stats import joint_digest, outcome_digest

NO_TRADE_LIMIT = 1_000_000
# E2's grid files hold exactly these, in this order (regression.py rebuilds them byte for byte).
E2_KEYS = ("status", "end_pos", "n_entries", "events", "balance", "n_cap", "n_floor", "n_long", "by_session", "joint")


def resolve(signals: dict[str, np.ndarray], market: Market, first_per_bar: bool) -> dict[str, np.ndarray]:
    """Signal timestamps -> bar positions, refusing anything the recording and the bars disagree on."""
    ts, n = market.ts_ns, len(market.ts_ns)
    decided = signals["ts_ns"]
    if np.any(np.diff(decided) < 0):
        raise ValueError("signals are out of order")
    bar_i = np.searchsorted(ts, decided)
    if len(decided) and (bar_i.max() >= n or np.any(ts[bar_i] != decided)):
        raise ValueError("a signal's decision time is not a bar")
    filled = signals["fill_ts_ns"] >= 0
    if np.any(bar_i[filled] + 1 >= n) or np.any(ts[bar_i[filled] + 1] != signals["fill_ts_ns"][filled]):
        raise ValueError("a recorded fill is not on the bar after its decision")
    exits = signals["exit_ts_ns"]
    scripted = exits >= 0
    exit_i = np.full(len(decided), NO_EXIT, dtype=np.int64)
    exit_i[scripted] = np.searchsorted(ts, exits[scripted])
    if np.any(exit_i[scripted] >= n) or np.any(ts[exit_i[scripted]] != exits[scripted]):
        raise ValueError("a signal's exit time is not a bar")
    out = dict(signals, bar_i=bar_i.astype(np.int64), exit_i=exit_i)
    if first_per_bar and len(decided):
        keep = np.concatenate(([True], np.diff(bar_i) != 0))
        out = {name: values[keep] for name, values in out.items()}
    return out


def rules_for(strategy: EvalStrategy, config: Config, base: PropRulesConfig) -> PropRulesConfig:
    rules = strategy.prop_rules(base)
    return dataclasses.replace(
        rules, consistency_max_pct=config.consistency,
        daily_loss_limit=rules.daily_loss_limit if config.dll_on else None,
    )


def sizes(strategy: EvalStrategy, config: Config, sl_points: np.ndarray, point_value: float, cap: int):
    """(contracts, cap_binds, floor_overshoots) per signal, by the strategy's own rule."""
    n = len(sl_points)
    contracts = np.zeros(n, dtype=np.int32)
    cap_binds = np.zeros(n, dtype=bool)
    floor = np.zeros(n, dtype=bool)
    if config.contracts is not None:
        if config.contracts > cap:
            raise ValueError(f"{config.contracts} contracts is over the account's cap of {cap}")
        contracts[:] = config.contracts
        return contracts, cap_binds, floor
    limit = cap if strategy.max_contracts is None else min(cap, strategy.max_contracts)
    for stop in np.unique(sl_points):
        wanted = math.floor(config.risk_usd / (float(stop) * point_value))
        at = sl_points == stop
        if strategy.floor == "one_lot":
            contracts[at], floor[at] = min(max(wanted, 1), limit), wanted < 1
        else:
            contracts[at] = max(min(wanted, limit), 0)
        cap_binds[at] = wanted > limit
    return contracts, cap_binds, floor


def arm(resolved: dict[str, np.ndarray], market: Market, session_arm: str | None) -> dict[str, np.ndarray]:
    if session_arm != "ny_only":
        return resolved
    keep = market.session[resolved["bar_i"]] == SESSION_NY
    return {name: values[keep] for name, values in resolved.items()}


def prepare(
    strategy: EvalStrategy, resolved: dict[str, np.ndarray], market: Market, config: Config, spec: ContractSpec,
    cap: int, null_seed: int | None,
) -> SignalArrays:
    """Size, direct and target one run's signals."""
    taken = arm(resolved, market, config.session_arm)
    sl = np.where(taken["sl_points"] > 0, taken["sl_points"], np.inf)
    contracts, cap_binds, floor = sizes(strategy, config, sl, spec.point_value, cap)
    if config.target_r is None:
        tp = np.full(len(sl), np.inf)
    else:
        tp = strategy.tp_points(sl, config.target_r, spec.tick_size)
    side = taken["side"] if null_seed is None else null_sides(null_seed, taken["ts_ns"])
    return SignalArrays(
        bar_i=taken["bar_i"], side=side.astype(np.int8), trigger=taken["side"].astype(np.int8), kind=taken["kind"],
        level=taken["level"], contracts=contracts, sl_points=sl, tp_points=tp.astype(np.float64),
        exit_i=taken["exit_i"], cap_binds=cap_binds, floor_overshoots=floor,
    )


def start_arrays(market: Market, sessions: SessionsConfig, horizon: int):
    """(start dates, first bars, end bars, day ordinals): the same windows the engine runs in parity."""
    days = [dt.date.fromordinal(int(d)) for d in np.unique(market.wall_day)]
    starts = attempt_start_dates(days, horizon)
    if not starts:
        raise ValueError(f"{len(days)} trading days are too few for a {horizon}-day attempt")
    anchors = [session_anchor_utc(d, "globex_reopen", sessions).value for d in starts]
    first = np.searchsorted(market.ts_ns, np.array(anchors, dtype=np.int64))
    ends = np.array([
        np.searchsorted(market.ts_ns, attempt_window_end(days, d, sessions, horizon).value) for d in starts
    ])
    return starts, first, ends, np.array([d.toordinal() for d in days], dtype=np.int32)


def run_config(
    strategy: EvalStrategy, market: Market, resolved: dict[str, np.ndarray], config: Config, symbol: str, ctx: Context,
    first_bars: np.ndarray, end_bars: np.ndarray, day_ordinals: np.ndarray, seeds: int, horizon: int,
) -> dict[str, np.ndarray]:
    """Row 0 is the strategy, then seed 0, 1, ... `end_pos` is the position, in the start list, of the attempt's
    last trading day (a start at position p is trading day p + 1)."""
    spec = ctx.contracts[symbol]
    rules = rules_for(strategy, config, ctx.base_rules)
    max_trades = NO_TRADE_LIMIT if config.max_trades is None else config.max_trades
    terms = make_terms(rules, spec, ctx.slippage_ticks, max_trades, config.profit_stop)
    cap = max_micros(rules)
    runs = (None, *range(seeds))
    n_runs, n_starts = len(runs), len(first_bars)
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
        "n_skipped": np.zeros(n_runs, dtype=np.int64),
    }
    digests = []
    positions = np.arange(n_starts)
    signals_total = signals_skipped = 0
    for r, seed in enumerate(runs):
        run = prepare(strategy, resolved, market, config, spec, cap, seed)
        if seed is None:
            signals_total, signals_skipped = len(run.bar_i), int((run.contracts == 0).sum())
        result = simulate(market, run, terms, first_bars, end_bars)
        status = result["status"]
        last_day = np.where(
            status == STATUS_INCOMPLETE, positions + horizon - 1,
            np.searchsorted(day_ordinals, market.wall_day[np.maximum(result["end_bar"], 0)]) - 1,
        )
        fills = sum(result[name] for name in FILL_COUNTS)
        out["status"][r] = status
        out["end_pos"][r] = last_day
        out["n_entries"][r] = result["n_entries"]
        out["events"][r] = result["events"]
        out["balance"][r] = result["balance"]
        for name in ("n_cap", "n_floor", "n_long", "n_skipped"):
            out[name][r] = result[name].sum()
        out["by_session"][r] = result["by_session"]
        digests.append(outcome_digest(status, last_day, fills, result["balance"]))
    out["joint"] = np.array(joint_digest(digests))
    out["signals_total"] = np.array(signals_total)
    out["signals_skipped"] = np.array(signals_skipped)
    return out
