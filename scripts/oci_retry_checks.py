"""The decisions .github/workflows/oci-vm-retry.yml takes from Oracle's answers (docs/infra/oci-retry.md).

It reads files the workflow wrote from `oci` output. That output carries OCIDs and request URLs and the logs are
public, so nothing from it is printed except an HTTP status and an error code made of letters.

  create-error --stderr F    why creating the apply job failed: prints "<kind> <status> <code>"
                             kind: ratelimited (429 TooManyRequests), conflict (any 409) or error
  busy --jobs F              exit 0 if a job on the stack is still active, 1 if none is
  refused-streak --runs F --need N
                             exit 0 if the newest N earlier runs in a row each ended with an attempt that Oracle
                             refused or throttled (no apply job created), 1 if not

`busy` exits 2 if the job list cannot be read, `refused-streak` if the run list cannot. An empty job file is an empty
list: `oci` prints nothing when there are no jobs.

The watchdog counts attempts, not hours, so a night with the laptop off (few runs) never trips it. A run records that
it was refused by completing the step REFUSED_STEP; the run file has one JSON object a line: id, conclusion and the
steps (name, conclusion) of a finished run, as `gh api .../actions/runs/ID/jobs` returns them.

Oracle does not document which code CreateJob returns while another job runs on the stack, so `conflict` is only a
hint: the workflow confirms it with `busy` on a fresh job list before it stays quiet.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ACTIVE_STATES = {"ACCEPTED", "IN_PROGRESS", "CANCELING"}
# The workflow step that runs, and so succeeds, only in a run whose attempt was refused or throttled.
REFUSED_STEP = "Attempt refused (no apply job created)"


def classify_create_error(stderr_text: str) -> tuple[str, str, str]:
    """(kind, status, code) from the CLI's error output: a "ServiceError:" line and then a JSON object."""
    body: dict = {}
    start = re.search(r"^\{", stderr_text, re.MULTILINE)
    if start:
        try:
            parsed, _ = json.JSONDecoder().raw_decode(stderr_text, start.start())
        except ValueError:
            parsed = None
        if isinstance(parsed, dict):
            body = parsed
    status = str(body.get("status", ""))
    status = status if re.fullmatch(r"\d{3}", status) else "none"
    code = str(body.get("code", ""))
    code = code if re.fullmatch(r"[A-Za-z]{1,60}", code) else "none"
    if status == "429" and code == "TooManyRequests":
        return "ratelimited", status, code
    if status == "409":
        return "conflict", status, code
    return "error", status, code


def load_jobs(path: Path) -> list[dict]:
    """The `data` list of `oci resource-manager job list`. Raises ValueError or TypeError for anything else."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    data = json.loads(text).get("data")
    if not isinstance(data, list):
        raise TypeError("no job list in the output")
    return data


def is_busy(jobs: list[dict]) -> bool:
    return any(job.get("lifecycle-state") in ACTIVE_STATES for job in jobs)


def was_refused(run: dict) -> bool:
    """A finished run whose attempt was refused: it ended green and completed the REFUSED_STEP step."""
    return run["conclusion"] == "success" and any(
        step["name"] == REFUSED_STEP and step["conclusion"] == "success" for step in run["steps"]
    )


def refused_streak(runs: list[dict]) -> int:
    """How many of the newest runs in a row were refused. A cancelled or skipped run made no attempt: it is passed
    over. Anything else that is not a refusal (a job created, a red run) ends the streak."""
    streak = 0
    for run in sorted(runs, key=lambda r: r["id"], reverse=True):
        if run["conclusion"] in ("cancelled", "skipped"):
            continue
        if not was_refused(run):
            break
        streak += 1
    return streak


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create-error").add_argument("--stderr", type=Path, required=True)
    commands.add_parser("busy").add_argument("--jobs", type=Path, required=True)
    streak = commands.add_parser("refused-streak")
    streak.add_argument("--runs", type=Path, required=True)
    streak.add_argument("--need", type=int, required=True)
    args = parser.parse_args(argv)

    if args.command == "create-error":
        print(*classify_create_error(args.stderr.read_text(encoding="utf-8", errors="replace")))
        return 0

    if args.command == "busy":
        try:
            return 0 if is_busy(load_jobs(args.jobs)) else 1
        except (OSError, ValueError, TypeError, AttributeError):
            print("the job list could not be read", file=sys.stderr)
            return 2

    try:
        runs = [json.loads(line) for line in args.runs.read_text(encoding="utf-8").splitlines() if line.strip()]
        count = refused_streak(runs)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print("the run list could not be read", file=sys.stderr)
        return 2
    print(f"{count} of the last {args.need} earlier attempts in a row were refused or throttled")
    return 0 if count >= args.need else 1


if __name__ == "__main__":
    sys.exit(main())
