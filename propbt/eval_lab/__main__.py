"""Command line.

    python -m propbt.eval_lab e2-regression           # rebuild E2's grid files and compare (do this first)
    python -m propbt.eval_lab parity SPEC.json        # engine vs simulator; writes the certificate
    python -m propbt.eval_lab run SPEC.json           # the sweep, detached; refused without a certificate
    python -m propbt.eval_lab status [JOB_ID]
    python -m propbt.eval_lab cancel JOB_ID
    python -m propbt.eval_lab import FILE --tz ZONE --symbol MNQ --bar-minutes 5
    python -m propbt.eval_lab screen STRATEGY --instrument MNQ [--dry-run] [--chain]   # stage 1, natively; logged ideas only
    python -m propbt.eval_lab chain STRATEGY --instrument MNQ     # a screened survivor: parity, then its logged sweep
    python -m propbt.eval_lab screen-queue ID [ID ...] [--chain]  # several logged ideas in turn, memory-aware, detached

`parity` and `run` detach and return at once; `--foreground` keeps them in this process. Both resume when
started again.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path


def _say(message: str) -> None:
    print(message, flush=True)


def _spec(path: str):
    from propbt.eval_lab.grid import GridSpec

    return GridSpec.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def _parity(args) -> int:
    from propbt.eval_lab import job, parity, workers

    spec, strategy, ctx, _, _ = job.resolve_spec(_spec(args.spec))
    directory = parity.directory(strategy, spec, ctx.base_rules.rules_version)
    if not args.foreground:
        directory.mkdir(parents=True, exist_ok=True)
        pid = job.detach(["parity", args.spec, "--foreground", *_workers_flag(args)], directory / "parity.log")
        _say(json.dumps({"pid": pid, "log": str(directory / "parity.log")}))
        return 0
    job._take_lock(directory)
    try:
        with workers.keep_awake():
            every = [0]

            def progress(done: int, total: int) -> None:
                if done - every[0] >= 25 or done == total:
                    every[0] = done
                    _say(f"parity {done} / {total}")

            result = parity.run(spec, log=_say, on_progress=progress, limit=args.workers)
    finally:
        (directory / "lock").unlink(missing_ok=True)
    return 0 if result["clean"] else 1


def _workers_flag(args) -> list[str]:
    return [] if args.workers is None else ["--workers", str(args.workers)]


def _import(args) -> int:
    from propbt.eval_lab import trades

    given = {name: getattr(args, name) for name in trades.DEFAULT_TOLERANCE if getattr(args, name) is not None}
    try:
        manifest = trades.import_trades(
            Path(args.file), args.tz, args.symbol, args.data_version, args.bar_minutes, given, args.name,
            args.fill_mode,
        )
    except trades.ImportRefused as refused:
        _say(json.dumps({"refused": str(refused), "report": refused.report}, indent=1))
        if refused.report:
            _say(f"fill mode used: {refused.report['fill_mode_used']} (requested {args.fill_mode})")
        return 1
    _say(json.dumps(manifest, indent=1))
    _say(f"fill mode used: {manifest['fill_mode']} (requested {args.fill_mode})")
    return 0


def _screen(args: argparse.Namespace) -> int:
    from propbt.eval_lab import workers
    from propbt.eval_lab.screen import chain
    from propbt.eval_lab.screen import run as screen_run
    from propbt.eval_lab.screen.idea import ScreenRefused

    try:
        with workers.keep_awake():
            done = screen_run.run(args.strategy, args.instrument, dry_run=args.dry_run, log=_say)
        if args.chain and not args.dry_run:
            _say(f"screened: {done['verdict']}")
            if done["verdict"] != "SURVIVES THE SCREEN":
                _say("not chained: only a survivor goes on to the Eval Lab")
                return 0
            chain.run(args.strategy, args.instrument, log=_say, limit=args.workers)
    except ScreenRefused as refused:
        _say(f"refused: {refused}")
        return 2
    return 0


def _chain(args: argparse.Namespace) -> int:
    from propbt.eval_lab.screen import chain
    from propbt.eval_lab.screen.idea import ScreenRefused

    try:
        done = chain.run(args.strategy, args.instrument, log=_say, limit=args.workers)
    except ScreenRefused as refused:
        _say(f"refused: {refused}")
        return 2
    return 0 if done["chained"] else 1


def _screen_queue(args: argparse.Namespace) -> int:
    from propbt.eval_lab import job
    from propbt.eval_lab.screen import queue
    from propbt.eval_lab.screen import run as screen_run

    if not args.foreground:
        stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
        log_path = screen_run.screens_dir() / f"queue-{stamp}.log"
        flags = ["--instrument", args.instrument, *(["--chain"] if args.chain else []), *_workers_flag(args)]
        pid = job.detach(["screen-queue", *args.ideas, "--foreground", *flags], log_path)
        _say(json.dumps({"pid": pid, "log": str(log_path)}))
        return 0
    state = queue.run(args.ideas, args.instrument, chain_survivors=args.chain, limit=args.workers, log=_say)
    bad = {"failed", "refused"}
    return 1 if any(item["status"] in bad for item in state["items"].values()) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m propbt.eval_lab")
    commands = parser.add_subparsers(dest="command", required=True)
    regression = commands.add_parser("e2-regression", help="rebuild E2's published grid files and compare")
    for name in ("parity", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("spec", help="a grid spec (JSON)")
        sub.add_argument("--foreground", action="store_true")
        sub.add_argument("--workers", type=int, default=None, help="at most this many")
    regression.add_argument("--workers", type=int, default=None, help="at most this many")
    commands.add_parser("status").add_argument("job_id", nargs="?")
    commands.add_parser("cancel").add_argument("job_id")
    add = commands.add_parser("import", help="import a TradingView trade list (XLSX or CSV)")
    add.add_argument("file")
    add.add_argument("--tz", required=True, help="the chart timezone of the export, e.g. Europe/Dublin")
    add.add_argument("--symbol", required=True, choices=("MNQ", "MES"))
    add.add_argument("--data-version", type=int, default=2)
    add.add_argument("--bar-minutes", type=int, default=1, help="the chart's bar length")
    add.add_argument("--fill-mode", choices=("auto", "bar", "level"), default="auto",
                     help="bar: fills at bar open/close; level: fills on the exported levels inside the bar; "
                          "auto: decided from the prices (the mode used is printed)")
    add.add_argument("--name")
    add.add_argument("--max-trade-points", type=float, default=None)
    add.add_argument("--min-share-within", type=float, default=None)
    add.add_argument("--max-total-share", type=float, default=None)
    screen = commands.add_parser("screen", help="stage 1 on the platform: run a logged idea at 1 contract, in-sample")
    screen.add_argument("strategy", help="the idea's strategy id or idea id, as in its screen block (e.g. a1)")
    screen.add_argument("--instrument", default="MNQ", choices=("MNQ", "MES"))
    screen.add_argument("--dry-run", action="store_true", help="run every check, then stop")
    screen.add_argument("--chain", action="store_true", help="if it survives, go on to parity and its logged sweep")
    screen.add_argument("--workers", type=int, default=None, help="at most this many (for the chain)")
    chain = commands.add_parser("chain", help="a screened survivor: parity, then the sweep its block logged")
    chain.add_argument("strategy")
    chain.add_argument("--instrument", default="MNQ", choices=("MNQ", "MES"))
    chain.add_argument("--workers", type=int, default=None, help="at most this many")
    queue = commands.add_parser("screen-queue", help="screen several logged ideas in turn (detached unless --foreground)")
    queue.add_argument("ideas", nargs="+", help="idea ids or strategy ids, as in their screen blocks")
    queue.add_argument("--instrument", default="MNQ", choices=("MNQ", "MES"))
    queue.add_argument("--chain", action="store_true", help="chain each survivor into the Eval Lab afterwards")
    queue.add_argument("--foreground", action="store_true")
    queue.add_argument("--workers", type=int, default=None, help="at most this many")
    args = parser.parse_args(argv)

    if args.command == "screen":
        return _screen(args)
    if args.command == "chain":
        return _chain(args)
    if args.command == "screen-queue":
        return _screen_queue(args)
    if args.command == "e2-regression":
        from propbt.eval_lab import regression as module

        return 1 if module.run(log=_say, limit=args.workers)["n_different"] else 0
    if args.command == "parity":
        return _parity(args)
    if args.command == "import":
        return _import(args)

    from propbt.eval_lab import job

    if args.command == "run":
        if not args.foreground:
            _say(json.dumps(job.start(_spec(args.spec))))
            return 0
        return 0 if job.run(_spec(args.spec), log=_say, limit=args.workers)["status"] == "done" else 1
    if args.command == "status":
        _say(json.dumps(job.get(args.job_id) if args.job_id else job.list_jobs(), indent=1))
    else:
        _say(json.dumps(job.cancel(args.job_id), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
