"""`python -m propbt.eval_lab screen <strategy> --instrument MNQ`: check the idea was logged, run it, record it."""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from propbt.data import versions
from propbt.eval_lab import store
from propbt.eval_lab.screen import idea as ideas
from propbt.eval_lab.screen import registry, report
from propbt.eval_lab.screen.idea import Idea, ScreenRefused
from propbt.reporting.metrics import Trade
from propbt.research.pass_lab.guard import load_in_sample

ET = "America/New_York"


def screens_dir() -> Path:
    return store.root() / "screens"


def result_path(idea: Idea, instrument: str) -> Path:
    return screens_dir() / f"{idea.id}_{instrument}_{idea.params_hash}.json"


def require(
    selector: str, instrument: str, log_path: Path = ideas.LOG_PATH,
) -> tuple[Idea, registry.ScreenStrategy]:
    """Every refusal, in order. Returns the idea and its strategy only when the run is allowed."""
    idea = ideas.find(selector, log_path)
    if instrument not in idea.instruments:
        raise ScreenRefused(f"{idea.id} was logged for {list(idea.instruments)}, not {instrument}: log it first")
    try:
        strategy = registry.get(idea.strategy)
    except KeyError as error:
        raise ScreenRefused(str(error.args[0])) from error
    versions.check_version(idea.data_version)
    ideas.check_committed(idea, log_path)
    if strategy.params_hash() != idea.params_hash:
        raise ScreenRefused(
            f"{idea.id}: the strategy's hash is {strategy.params_hash()}, the logged block says {idea.params_hash}: "
            "the strategy changed since it was logged (log the change first)"
        )
    if ideas.has_result(idea, instrument, log_path):
        raise ScreenRefused(f"{idea.id} already has a native screen result for {instrument}")
    return idea, strategy


def trade_rows(trades: list[Trade]) -> list[dict[str, Any]]:
    return [
        {"entry_ts": t.entry_ts.isoformat(), "exit_ts": t.exit_ts.isoformat(), "side": t.side.value,
         "entry_price": t.entry_price, "exit_price": t.exit_price, "exit": t.exit_type.value, "net_pnl": t.realized_pnl}
        for t in trades
    ]


def run(
    selector: str, instrument: str = "MNQ", *, dry_run: bool = False, log_path: Path = ideas.LOG_PATH,
    log: Callable[[str], None] = print, today: dt.date | None = None,
) -> dict[str, Any]:
    idea, strategy = require(selector, instrument, log_path)
    log(f"{idea.id} ({idea.purpose}): {instrument}, data version {idea.data_version}, 1 contract, in-sample only; "
        f"strategy hash {idea.params_hash} matches, block committed")
    if dry_run:
        log("dry run: every check passed; nothing was run or written")
        return {"id": idea.id, "dry_run": True}
    bars = load_in_sample(instrument, data_version=idea.data_version)
    log(f"{len(bars):,} in-sample bars; running the engine")
    trades = sorted(strategy.trades(bars, instrument, idea.data_version), key=lambda t: t.entry_ts)
    pnl = np.array([t.realized_pnl for t in trades], dtype=np.float64)
    years = [int(t.entry_ts.tz_convert(ET).year) for t in trades]
    result = report.evaluate(pnl, years, idea.kill)
    first = trades[0].entry_ts.tz_convert(ET).date() if trades else None
    last = trades[-1].entry_ts.tz_convert(ET).date() if trades else None
    text = report.markdown(
        idea, instrument, result, today=today or dt.date.today(), strategy_hash=idea.params_hash,
        committed_at=ideas.head(log_path), first_trade=first, last_trade=last,
    )
    path = result_path(idea, instrument)
    store.write_json(path, {"idea": idea.id, "instrument": instrument, "params_hash": idea.params_hash,
                            "data_version": idea.data_version, "result": result.to_dict(),
                            "trades": trade_rows(trades)})
    ideas.append_result(idea, instrument, text, log_path)
    log(text)
    log(f"appended to {log_path.name} (not committed); trades in {path}")
    return {"id": idea.id, "dry_run": False, "verdict": result.verdict, "reasons": result.reasons,
            "result": result.to_dict(), "path": str(path)}
