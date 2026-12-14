"""A sweep as a background job: detached, resumable, one copy at a time, memory-aware, cancellable.

    job directory: prereg.json (write-once, before the first simulation), job.json (state and progress),
    lock, stop (ask it to stop), shards/<config>.npz (one atomic file per config), results.json, job.log

It refuses to start without a current parity certificate. A killed run is started again with the same spec and
resumes: finished shards are skipped.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from functools import lru_cache
from pathlib import Path

import psutil

from propbt.eval_lab import cache, parity, register, results, store, workers
from propbt.eval_lab.context import load_context
from propbt.eval_lab.grid import GridSpec, canonical, configs, validate
from propbt.eval_lab.run import run_config, start_arrays
from propbt.eval_lab.strategies import get_strategy
from propbt.research.pass_lab.cache import load_arrays, save_arrays

JOB_ID = re.compile(r"[0-9a-f]{12}")
HEARTBEAT_SECONDS = 10
ACTIVE = ("queued", "running")


class JobRunning(RuntimeError):
    """A copy of this job is already running."""


class UnknownJob(KeyError):
    pass


def resolve_spec(spec: GridSpec) -> tuple:
    """(validated spec, strategy, context, job directory, job id)."""
    strategy = get_strategy(spec.strategy)
    spec = validate(spec, strategy)
    ctx = load_context()
    if spec.symbol not in ctx.contracts:
        raise ValueError(f"unknown symbol {spec.symbol!r}")
    directory = store.job_dir(strategy, spec, ctx.base_rules.rules_version)
    job_id = store.sha(directory.relative_to(store.strategy_dir(strategy).parent).as_posix())
    return spec, strategy, ctx, directory, job_id


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


class _State:
    """job.json, rewritten on every change and every few seconds while running."""

    def __init__(self, directory: Path, **fields):
        self.path = directory / "job.json"
        self.fields = fields
        self.lock = threading.Lock()
        self.stage_started = time.time()
        self.stage_start_done = 0
        self.save()

    def save(self, **changes) -> None:
        with self.lock:
            self.fields.update(changes, heartbeat_utc=_now())
            # On Windows the replace fails while a reader has the file open: the next beat writes it.
            with contextlib.suppress(PermissionError):
                store.write_json(self.path, self.fields)

    def stage(self, name: str, done: int = 0, total: int = 0) -> None:
        self.stage_started, self.stage_start_done = time.time(), done
        self.save(stage=name, done=done, total=total, eta_seconds=None)

    def progress(self, done: int, total: int) -> None:
        ran = done - self.stage_start_done
        eta = None if ran <= 0 else round((time.time() - self.stage_started) / ran * (total - done))
        self.save(done=done, total=total, eta_seconds=eta)


@contextlib.contextmanager
def _heartbeat(state: _State):
    stop = threading.Event()

    def beat():
        while not stop.wait(HEARTBEAT_SECONDS):
            state.save()

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def alive(pid: int | None, directory: Path) -> bool:
    """Is that process still this job's runner?"""
    if not pid or not psutil.pid_exists(pid):
        return False
    try:
        lock = json.loads((directory / "lock").read_text(encoding="utf-8"))
        return lock["pid"] == pid and abs(psutil.Process(pid).create_time() - lock["started"]) < 1
    except (OSError, ValueError, KeyError, psutil.Error):
        return False


def _take_lock(directory: Path) -> None:
    path = directory / "lock"
    directory.mkdir(parents=True, exist_ok=True)
    mine = json.dumps({"pid": os.getpid(), "started": psutil.Process().create_time()})
    for _ in range(2):
        try:
            with open(path, "x", encoding="utf-8") as f:
                f.write(mine)
            return
        except FileExistsError:
            try:
                pid = json.loads(path.read_text(encoding="utf-8"))["pid"]
            except (OSError, ValueError, KeyError):
                pid = None
            if alive(pid, directory):
                raise JobRunning(f"this job is already running (pid {pid})") from None
            path.unlink(missing_ok=True)          # left behind by a run that was killed
    raise JobRunning("another process took the lock")


@lru_cache(maxsize=1)
def _grid_setup(strategy_id: str, symbol: str, data_version: int, horizon: int):
    setup = parity._setup(strategy_id, symbol, data_version)
    ctx, strategy, market, resolved = setup
    start_dates, first_bars, end_bars, day_ordinals = start_arrays(market, ctx.sessions, horizon)
    return ctx, strategy, market, resolved, start_dates, first_bars, end_bars, day_ordinals


def run_shard(spec_dict: dict, config, path: Path) -> None:
    """One config over every start and seed. Runs in a worker process."""
    spec = GridSpec.from_dict(spec_dict)
    ctx, strategy, market, resolved, _, first_bars, end_bars, days = _grid_setup(
        spec.strategy, spec.symbol, spec.data_version, spec.horizon_days)
    arrays = run_config(strategy, market, resolved, config, spec.symbol, ctx, first_bars, end_bars, days,
                        spec.seeds, spec.horizon_days)
    save_arrays(path, arrays, compressed=True)


def prereg(spec: GridSpec, strategy, ctx, the_configs) -> dict:
    return {
        "spec": spec.to_dict(),
        "configs": [c.id for c in the_configs],
        "params": strategy.params(),
        "params_hash": store.params_hash(strategy),
        "rules_version": ctx.base_rules.rules_version,
        "rules_hash": store.files_hash(("config/prop_rules.yaml",)),
        "sim_hash": store.sim_hash(strategy),
        "data_sha256": store.data_hash(spec.symbol, spec.data_version),
        "evidence_rule": "L=60 block-bootstrap CI of the gap above zero and the gap above every seed's best gap over "
                         "every config in the register",
        "created_utc": _now(),
    }


def run(spec: GridSpec, log=lambda m: print(m, flush=True), limit: int | None = None) -> dict:
    """Run in this process. Returns the final state."""
    spec, strategy, ctx, directory, job_id = resolve_spec(spec)
    certificate = parity.require_certificate(spec)
    _take_lock(directory)
    stop_file = directory / "stop"
    stop_file.unlink(missing_ok=True)
    should_stop = stop_file.exists
    state = _State(directory, id=job_id, status="running", pid=os.getpid(), spec=spec.to_dict(), started_utc=_now(),
                   finished_utc=None, error=None, stage="starting", done=0, total=0, eta_seconds=None)

    def note(message: str) -> None:
        log(message)
        state.save(message=message)

    try:
        with workers.keep_awake(), _heartbeat(state):
            todo = cache.missing_months(strategy, spec.symbol, spec.data_version)
            state.stage("record signals", 0, len(todo))
            done = [0]
            workers.run_tasks(cache.record_month, todo, should_stop=should_stop, log=note, limit=limit,
                              on_done=lambda *_: (done.__setitem__(0, done[0] + 1), state.progress(done[0], len(todo))))
            cache.merge(strategy, spec.symbol, spec.data_version)

            the_configs = configs(spec)
            registration = prereg(spec, strategy, ctx, the_configs)
            store.write_once(directory / "prereg.json", registration, ignore=("created_utc",))
            store.write_json(directory / "parity.json", certificate)

            shards = {c.id: directory / "shards" / f"{c.id}.npz" for c in the_configs}
            labels = {"job": job_id, "params_hash": store.params_hash(strategy), "symbol": spec.symbol,
                      "data_version": spec.data_version}
            pending = [(spec.to_dict(), c, shards[c.id]) for c in the_configs if not shards[c.id].exists()]
            finished = [len(the_configs) - len(pending)]
            state.stage("simulate", finished[0], len(the_configs))

            def record(config) -> None:
                arrays = load_arrays(shards[config.id])
                register.add(strategy, [register.entry(arrays, config_id=config.id, **labels)])

            for c in the_configs:                       # a run killed between a shard and its register line
                if shards[c.id].exists():
                    record(c)

            def on_shard(args, _result):
                record(args[1])
                finished[0] += 1
                state.progress(finished[0], len(the_configs))

            workers.run_tasks(run_shard, pending, on_done=on_shard, should_stop=should_stop, log=note, limit=limit)

            state.stage("statistics")
            _, _, _, _, start_dates, _, _, day_ordinals = _grid_setup(
                spec.strategy, spec.symbol, spec.data_version, spec.horizon_days)
            days = [dt.date.fromordinal(int(d)) for d in day_ordinals]
            meta = {"strategy": strategy.id, "symbol": spec.symbol, "rules_version": ctx.base_rules.rules_version,
                    "sim_hash": store.sim_hash(strategy), "data_sha256": registration["data_sha256"],
                    "params_hash": store.params_hash(strategy), "params": strategy.params(),
                    "parity": {k: certificate[k] for k in ("expected", "mismatches", "not_bit_identical")}}
            document = results.aggregate(spec, strategy, the_configs, lambda c: shards[c.id], start_dates, days,
                                         job_id, meta)
            results.write(directory / "results.json", document)
        state.save(status="done", stage="done", finished_utc=_now(), eta_seconds=0, message=document["headline"])
        log(document["headline"])
        log(document["caveat"])
    except workers.Stopped:
        state.save(status="cancelled", finished_utc=_now())
        log("stopped; finished configs are kept")
    except BaseException as e:
        state.save(status="failed", finished_utc=_now(), error=f"{type(e).__name__}: {e}")
        raise
    finally:
        stop_file.unlink(missing_ok=True)
        (directory / "lock").unlink(missing_ok=True)
    return state.fields


def detach(arguments: list[str], log_path: Path) -> int:
    """Start `python -m propbt.eval_lab ARGUMENTS` on its own, so it outlives this process. Returns its pid."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    flags = {}
    if sys.platform == "win32":
        flags["creationflags"] = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
                                  | subprocess.CREATE_BREAKAWAY_FROM_JOB)
    else:
        flags["start_new_session"] = True
    command = [sys.executable, "-m", "propbt.eval_lab", *arguments]
    with open(log_path, "a", encoding="utf-8") as out:
        try:
            process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **flags)
        except PermissionError:          # a parent job object that does not allow breaking away
            flags["creationflags"] &= ~subprocess.CREATE_BREAKAWAY_FROM_JOB
            process = subprocess.Popen(command, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **flags)
    return process.pid


def start(spec: GridSpec) -> dict:
    """Check the spec and the certificate, then run it detached."""
    spec, _, _, directory, job_id = resolve_spec(spec)
    parity.require_certificate(spec)
    existing = _state(directory)
    if existing and existing["status"] in ACTIVE and alive(existing.get("pid"), directory):
        raise JobRunning(f"job {job_id} is already running")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "spec.json").write_text(canonical(spec.to_dict()), encoding="utf-8")
    pid = detach(["run", str(directory / "spec.json"), "--foreground"], directory / "job.log")
    return {"id": job_id, "pid": pid, "directory": str(directory)}


def _state(directory: Path) -> dict | None:
    try:
        return store.read_json(directory / "job.json")
    except (OSError, ValueError):
        return None


def _described(directory: Path) -> dict | None:
    state = _state(directory)
    if state is None:
        return None
    if state["status"] in ACTIVE and not alive(state.get("pid"), directory):
        state = {**state, "status": "interrupted"}       # killed: start it again to resume
    return {**state, "has_results": (directory / "results.json").exists()}


def _directories() -> list[Path]:
    return [p.parent for root in store.roots() for p in root.glob("*/*/*/*/job.json")]


def list_jobs() -> list[dict]:
    jobs = [d for d in map(_described, _directories()) if d is not None]
    return sorted(jobs, key=lambda j: j.get("started_utc") or "", reverse=True)


def find(job_id: str) -> Path:
    if not JOB_ID.fullmatch(job_id or ""):
        raise UnknownJob(job_id)
    for directory in _directories():
        if (_state(directory) or {}).get("id") == job_id:
            return directory
    raise UnknownJob(job_id)


def get(job_id: str) -> dict:
    return _described(find(job_id))


def cancel(job_id: str) -> dict:
    """Ask a running job to stop after the config it is on."""
    directory = find(job_id)
    state = _described(directory)
    if state["status"] in ACTIVE:
        (directory / "stop").write_text(_now(), encoding="utf-8")
    return state
