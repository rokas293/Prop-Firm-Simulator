"""One attempt of a result's config, replayed through the REAL engine, day by day: the Eval Lab page's sample chart.

A job's results keep which start dates were the median passed and failed attempts (`sample_start`), not their
paths. This runs that one attempt again through the engine (the same call the parity gate makes) and reads the
balance and the loss floor off the engine's own day logs. Nothing is recomputed here: the numbers are the
engine's. The days are END-OF-DAY: the engine does not keep an intraday path, so a dip inside a day is not shown.

The attempt is the strategy's own, not a random-entry seed. The answer is cached in the job's folder.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Literal

import pandas as pd

from propbt.data import versions
from propbt.data.sessions import session_anchor_utc
from propbt.engine.convention import V3
from propbt.eval_lab import cache, parity, store
from propbt.eval_lab.grid import GridSpec, configs
from propbt.eval_lab.run import engine_credits, event_credits, rules_for
from propbt.eval_lab.strategies import WARMUP_DAYS, get_strategy
from propbt.research.pass_lab.guard import assert_in_sample, attempt_window_end
from propbt.sim.combine import run_combine_attempt

Outcome = Literal["passed", "failed"]
GRANULARITY = "end_of_day"


class NoSample(KeyError):
    """The config has no attempt with that outcome, or no such config."""


def sample_attempt(directory: Path, spec_dict: dict[str, Any], config_id: str, outcome: Outcome,
                   start_iso: str | None) -> dict[str, Any]:
    """The attempt starting `start_iso`, as the engine plays it. `directory` is the job's folder (the cache)."""
    if start_iso is None:
        raise NoSample(f"{config_id} has no {outcome} attempt to show")
    cached = directory / "samples" / f"{config_id}_{outcome}.json"
    if cached.exists():
        document: dict[str, Any] = store.read_json(cached)
        return document
    spec = GridSpec.from_dict(spec_dict)
    by_id = {c.id: c for c in configs(spec)}
    if config_id not in by_id:
        raise NoSample(f"no config {config_id!r} in this job")
    config = by_id[config_id]
    strategy = get_strategy(spec.strategy)
    setup = parity._setup(strategy.id, spec.symbol, spec.data_version)
    ctx, _, market, _ = setup
    start = dt.date.fromisoformat(start_iso)
    end_ts = attempt_window_end(parity._days(market), start, ctx.sessions, spec.horizon_days)
    df = cache.bars_frame(spec.symbol, spec.data_version)
    first = session_anchor_utc(start, "globex_reopen", ctx.sessions) - pd.Timedelta(days=WARMUP_DAYS)
    window = df.iloc[df.index.searchsorted(first): df.index.searchsorted(end_ts)]
    assert_in_sample(window, ctx.sessions)
    rules = rules_for(strategy, config, ctx.base_rules)
    credits = engine_credits(event_credits(strategy, config, ctx.contracts[spec.symbol], rules, ctx.slippage_ticks,
                                           None))
    with parity.engine_broker(False):
        attempt = run_combine_attempt(
            window, spec.symbol, lambda: strategy.engine_strategy(config, spec.symbol, ctx, None), ctx.contracts,
            rules, ctx.sessions, start_date=start, slippage_ticks=ctx.slippage_ticks, convention=V3,
            roll_schedule=versions.roll_schedule(spec.symbol, spec.data_version), cash_events=credits,
        )
    combine = attempt.combine
    document = {
        "job": directory.name, "config_id": config_id, "outcome": outcome, "start_date": start_iso,
        "granularity": GRANULARITY, "status": combine.status, "fail_reason": combine.fail_reason,
        "start_balance": rules.start_balance,
        "target_balance": rules.start_balance + rules.profit_target,
        "initial_floor": rules.start_balance - rules.mll_initial_offset,
        "days": [
            {"date": d.trading_day.isoformat(), "end_balance": d.end_balance, "daily_pnl": d.daily_pnl,
             "floor_after": d.mll_floor_after, "floor_frozen": d.mll_frozen_after,
             "daily_loss_locked": d.daily_loss_locked}
            for d in combine.day_logs
        ],
    }
    cached.parent.mkdir(parents=True, exist_ok=True)
    store.write_json(cached, document)
    return document
