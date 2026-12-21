"""Chain a screened idea into the Eval Lab: parity (engine vs simulator), then the sweep its block fixed in advance.

Only for an idea whose native screen SURVIVED, whose purpose is `screen` (a cross-check never chains), whose block
carries a `chain:` grid (written and committed before the screen result existed), and whose strategy already has an
`EvalStrategy` in eval_lab/strategies.py. That last one is a deliberate separate step: that file is hashed into every
parity certificate, so adding a strategy there invalidates the existing ones until `e2-regression` and parity are
re-run, and it is not something the screen does on its own.

The sweep counts in the strategy's register (register.jsonl) like any other, so best-of-N includes it.
"""
from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

from propbt.eval_lab import job, parity, store, workers
from propbt.eval_lab.grid import GridSpec
from propbt.eval_lab.screen import idea as ideas
from propbt.eval_lab.screen import run as screen_run
from propbt.eval_lab.screen.idea import Idea, ScreenRefused
from propbt.eval_lab.strategies import NATIVE

KIND = "Eval Lab chain"
_OWN_KEYS = ("strategy", "symbol", "data_version")


def spec_for(idea: Idea, instrument: str) -> GridSpec:
    """The block's grid with the idea's strategy, the instrument and its data version filled in."""
    if idea.chain is None:
        raise ScreenRefused(f"{idea.id} has no chain grid in its block; it was not logged for the Eval Lab")
    clash = [k for k in _OWN_KEYS if k in idea.chain]
    if clash:
        raise ScreenRefused(f"{idea.id}: the chain grid must not set {clash}; the block's own fields decide them")
    try:
        return GridSpec.from_dict({**idea.chain, "strategy": idea.strategy, "symbol": instrument,
                                   "data_version": idea.data_version})
    except (TypeError, ValueError) as error:
        raise ScreenRefused(f"{idea.id}: the chain grid is not a valid spec ({error})") from error


def require(
    selector: str, instrument: str, log_path: Path = ideas.LOG_PATH,
    registry: dict[str, Any] | None = None,
) -> tuple[Idea, GridSpec]:
    """Every refusal for a chain, in order. Returns the idea and the validated grid spec."""
    idea = ideas.find(selector, log_path)
    if idea.purpose != "screen":
        raise ScreenRefused(f"{idea.id} is a {idea.purpose}: it never chains into the Eval Lab")
    if instrument not in idea.instruments:
        raise ScreenRefused(f"{idea.id} was logged for {list(idea.instruments)}, not {instrument}")
    ideas.check_committed(idea, log_path)
    spec = spec_for(idea, instrument)
    if idea.strategy not in (NATIVE if registry is None else registry):
        raise ScreenRefused(
            f"{idea.id}: the Eval Lab has no strategy {idea.strategy!r}. Add its EvalStrategy to "
            "propbt/eval_lab/strategies.py as a logged step, run `python -m propbt.eval_lab e2-regression`, "
            "then chain (that file is hashed into every parity certificate)"
        )
    saved = screen_run.result_path(idea, instrument)
    if not saved.exists():
        raise ScreenRefused(f"{idea.id} has no native screen result for {instrument}: screen it first")
    verdict = store.read_json(saved)["result"]["verdict"]
    if verdict != "SURVIVES THE SCREEN":
        raise ScreenRefused(f"{idea.id}'s native screen verdict is {verdict}: only a survivor is chained")
    if ideas.has_result(idea, instrument, log_path, KIND):
        raise ScreenRefused(f"{idea.id} already has an Eval Lab chain result for {instrument}")
    try:
        spec, *_ = job.resolve_spec(spec)
    except (ValueError, KeyError) as error:
        raise ScreenRefused(f"{idea.id}: the chain grid does not validate ({error})") from error
    return idea, spec


def markdown(idea: Idea, instrument: str, document: dict[str, Any], certificate: dict[str, Any], job_id: str,
             today: dt.date) -> str:
    register = document["register"]
    lines = [
        f"{ideas.result_heading(idea.id, instrument, KIND)}{today.isoformat()}",
        (f"- **Grid** (fixed in the block before the screen result): {document['n_nominal']} configs, "
         f"{document['spec']['seeds']} random-entry seeds, in-sample only. Eval Lab job `{job_id}`."),
        (f"- **Parity first:** {certificate['expected']} attempts, {certificate['mismatches']} mismatches, "
         f"{certificate['not_bit_identical']} not bit-identical."),
        f"- **Headline:** {document['headline']}",
        (f"- **Best-of-N:** {document['caveat']} Register for this strategy: {register['configs_evaluated']} configs, "
         f"{register['distinct_outcomes']} distinct outcomes, {register['jobs']} job(s)."),
    ]
    return "\n".join(lines)


def run(
    selector: str, instrument: str = "MNQ", *, log_path: Path = ideas.LOG_PATH,
    log: Callable[[str], None] = print, limit: int | None = None, today: dt.date | None = None,
) -> dict[str, Any]:
    idea, spec = require(selector, instrument, log_path)
    log(f"{idea.id}: chaining into the Eval Lab ({spec.strategy}, {instrument}, data version {spec.data_version})")
    _, strategy, ctx, directory, job_id = job.resolve_spec(spec)
    parity_dir = parity.directory(strategy, spec, ctx.base_rules.rules_version)
    with workers.keep_awake():
        job._take_lock(parity_dir)
        try:
            certificate = parity.run(spec, log=log, limit=limit)
        finally:
            (parity_dir / "lock").unlink(missing_ok=True)
        if not certificate["clean"]:
            log("parity is not clean: no sweep was run")
            return {"id": idea.id, "chained": False, "parity_clean": False}
        state = job.run(spec, log=log, limit=limit)
    if state["status"] != "done":
        return {"id": idea.id, "chained": False, "parity_clean": True, "status": state["status"]}
    document = store.read_json(directory / "results.json")
    text = markdown(idea, instrument, document, certificate, job_id, today or dt.date.today())
    ideas.append_result(idea, instrument, text, log_path, KIND)
    log(text)
    return {"id": idea.id, "chained": True, "parity_clean": True, "job": job_id, "headline": document["headline"],
            "register": {k: document["register"][k] for k in ("configs_evaluated", "distinct_outcomes", "jobs")}}
