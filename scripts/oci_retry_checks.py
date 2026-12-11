"""The decisions .github/workflows/oci-vm-retry.yml takes from Oracle's answers (docs/infra/oci-retry.md).

It reads files the workflow wrote from `oci` output. That output carries OCIDs and request URLs and the logs are
public, so nothing from it is printed except an HTTP status and an error code made of letters.

  create-error --stderr F    why creating the apply job failed: prints "<kind> <status> <code>"
                             kind: ratelimited (429 TooManyRequests), conflict (any 409) or error
  busy --jobs F              exit 0 if a job on the stack is still active, 1 if none is
  recent-apply --jobs F      exit 0 if an apply job was created within --hours, 1 if none was

`busy` and `recent-apply` exit 2 if the job list cannot be read. An empty file is an empty list: `oci` prints
nothing when there are no jobs.

Oracle does not document which code CreateJob returns while another job runs on the stack, so `conflict` is only a
hint: the workflow confirms it with `busy` on a fresh job list before it stays quiet.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ACTIVE_STATES = {"ACCEPTED", "IN_PROGRESS", "CANCELING"}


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


def newest_apply(jobs: list[dict]) -> dt.datetime | None:
    created = [
        dt.datetime.fromisoformat(job["time-created"])
        for job in jobs if job.get("operation") == "APPLY"
    ]
    return max(created, default=None)


def main(argv: list[str] | None = None, now: dt.datetime | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create-error").add_argument("--stderr", type=Path, required=True)
    commands.add_parser("busy").add_argument("--jobs", type=Path, required=True)
    recent = commands.add_parser("recent-apply")
    recent.add_argument("--jobs", type=Path, required=True)
    recent.add_argument("--hours", type=float, required=True)
    args = parser.parse_args(argv)

    if args.command == "create-error":
        print(*classify_create_error(args.stderr.read_text(encoding="utf-8", errors="replace")))
        return 0

    try:
        jobs = load_jobs(args.jobs)
        newest = newest_apply(jobs) if args.command == "recent-apply" else None
        age = None if newest is None else (now or dt.datetime.now(dt.UTC)) - newest
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print("the job list could not be read", file=sys.stderr)
        return 2

    if args.command == "busy":
        return 0 if is_busy(jobs) else 1
    if age is None:
        print("no apply job in the stack's job list")
        return 1
    print(f"newest apply job: created {age.total_seconds() / 3600:.1f} hours ago")
    return 0 if age <= dt.timedelta(hours=args.hours) else 1


if __name__ == "__main__":
    sys.exit(main())
