"""Several logged ideas, one after another (overnight): `python -m propbt.eval_lab screen-queue A2 A3 ... [--chain]`.

Phase 1, the screens: every idea is checked first (a refusal is recorded and the rest go on), then the engine runs go
through `workers.run_tasks`, which times one run and sizes the pool from free memory. Workers only compute; this process
alone writes to EXPERIMENT_LOG.md, so appends never race. A screen that fails is recorded and the next one runs.
Phase 2 (`--chain`), one at a time: each survivor with a chain grid in its block goes through chain.py.

It resumes: an idea that already has its result is not run again, a survivor that already has its chain result is not
chained again. State is in `reports/eval_lab/screens/queue-<time>.json`, written after every step.
"""
from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from propbt.eval_lab import job, store, workers
from propbt.eval_lab.screen import chain
from propbt.eval_lab.screen import idea as ideas
from propbt.eval_lab.screen import run as screen_run
from propbt.eval_lab.screen.idea import ScreenRefused

LOCK_DIRNAME = "queue"


def _task(selector: str, instrument: str, log_path: str) -> dict[str, Any]:
    """In a worker: the screen's numbers for one idea. Never raises: a failure is a result."""
    try:
        computed = screen_run.compute(selector, instrument, Path(log_path))
    except ScreenRefused as refused:
        return {"selector": selector, "status": "refused", "message": str(refused)}
    except Exception as error:      # noqa: BLE001 - one idea's crash must not stop the night's queue
        return {"selector": selector, "status": "failed", "message": f"{type(error).__name__}: {error}"}
    return {"selector": selector, "status": "computed", "computed": computed}


def _save(path: Path, state: dict[str, Any]) -> None:
    store.write_json(path, state)


def run(
    selectors: list[str], instrument: str = "MNQ", *, chain_survivors: bool = False, limit: int | None = None,
    log_path: Path = ideas.LOG_PATH, log: Callable[[str], None] = print, today: dt.date | None = None,
    state_path: Path | None = None,
) -> dict[str, Any]:
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    state_path = state_path or screen_run.screens_dir() / f"queue-{stamp}.json"
    state: dict[str, Any] = {"instrument": instrument, "chain": chain_survivors, "started_utc": stamp,
                             "items": {s: {"status": "pending"} for s in selectors}}
    lock_dir = screen_run.screens_dir() / LOCK_DIRNAME
    job._take_lock(lock_dir)
    try:
        with workers.keep_awake():
            _save(state_path, state)
            tasks = []
            for selector in selectors:
                item = state["items"][selector]
                try:
                    idea, _ = screen_run.require(selector, instrument, log_path)
                except ScreenRefused as refused:
                    if "already has a native screen result" in str(refused):
                        item.update(status="screened", message="already has its result")
                    else:
                        item.update(status="refused", message=str(refused))
                    log(f"{selector}: {item['status']}: {item['message']}")
                    continue
                item.update(id=idea.id)
                tasks.append((selector, instrument, str(log_path)))
            _save(state_path, state)

            def on_done(args: tuple[Any, ...], outcome: dict[str, Any]) -> None:
                selector = args[0]
                item = state["items"][selector]
                if outcome["status"] != "computed":
                    item.update(status=outcome["status"], message=outcome["message"])
                    log(f"{selector}: {item['status']}: {item['message']}")
                else:
                    try:
                        done = screen_run.record(outcome["computed"], log_path, today=today, log=lambda _: None)
                        item.update(status="screened", verdict=done["verdict"], reasons=done["reasons"])
                        log(f"{selector}: {done['verdict']} {done['reasons']}")
                    except Exception as error:  # noqa: BLE001 - recorded, and the queue goes on
                        item.update(status="failed", message=f"{type(error).__name__}: {error}")
                        log(f"{selector}: failed while recording: {error}")
                _save(state_path, state)

            workers.run_tasks(_task, tasks, on_done=on_done, log=log, limit=limit)

            if chain_survivors:
                for selector in selectors:
                    item = state["items"][selector]
                    if item["status"] != "screened":
                        continue
                    try:
                        outcome = chain.run(selector, instrument, log_path=log_path, log=log, limit=limit, today=today)
                    except ScreenRefused as refused:
                        item["chain"] = f"not chained: {refused}"
                    except Exception as error:  # noqa: BLE001 - recorded, and the queue goes on
                        item["chain"] = f"failed: {type(error).__name__}: {error}"
                    else:
                        item["chain"] = "chained" if outcome["chained"] else f"not chained: {outcome}"
                    log(f"{selector}: {item['chain']}")
                    _save(state_path, state)
    finally:
        (lock_dir / "lock").unlink(missing_ok=True)
    state["finished_utc"] = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    _save(state_path, state)
    log(json.dumps({s: {k: v for k, v in i.items() if k != "id"} for s, i in state["items"].items()}, indent=1))
    return state

