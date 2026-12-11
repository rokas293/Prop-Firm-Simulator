"""What the OCI VM retry does with Oracle's answers: quiet on a rate limit or a running job, red on everything else,
and red when no apply job has been created for 6 hours.

The script is tested directly; the workflow's own "Apply the stack" and watchdog steps are run in bash with a fake
`oci`. Nothing here talks to Oracle. No market data needed.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts import oci_retry_checks as checks

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "oci-vm-retry.yml"
NOW = dt.datetime(2026, 12, 11, 12, 0, tzinfo=dt.UTC)


def _error(status: int, code: str) -> str:
    body = {"code": code, "message": "ocid1.example.oc1..secret", "status": status}
    return "ServiceError:\n" + json.dumps(body, indent=4) + "\n"


def _job(state: str = "FAILED", operation: str = "APPLY", hours_ago: float = 1, now: dt.datetime = NOW) -> dict:
    created = (now - dt.timedelta(hours=hours_ago)).isoformat()
    return {"lifecycle-state": state, "operation": operation, "time-created": created}


def _jobs_file(path: Path, *jobs: dict) -> Path:
    path.write_text(json.dumps({"data": list(jobs)}) if jobs else "", encoding="utf-8")
    return path


# ---- the script -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("stderr", "expected"), [
    (_error(429, "TooManyRequests"), ("ratelimited", "429", "TooManyRequests")),
    (_error(409, "IncorrectState"), ("conflict", "409", "IncorrectState")),
    (_error(429, "SomethingElse"), ("error", "429", "SomethingElse")),
    (_error(404, "NotAuthorizedOrNotFound"), ("error", "404", "NotAuthorizedOrNotFound")),
    (_error(500, "InternalServerError"), ("error", "500", "InternalServerError")),
    ("Connection to the endpoint timed out", ("error", "none", "none")),
    ("ServiceError:\n{not json", ("error", "none", "none")),
    ("", ("error", "none", "none")),
])
def test_why_creating_the_apply_job_failed(stderr, expected):
    assert checks.classify_create_error(stderr) == expected


def test_only_a_status_and_a_word_can_reach_the_public_log():
    leaky = _error(500, "ocid1.stack.oc1..aaaa")
    assert checks.classify_create_error(leaky) == ("error", "500", "none")


@pytest.mark.parametrize(("state", "busy"), [
    ("ACCEPTED", True), ("IN_PROGRESS", True), ("CANCELING", True),
    ("SUCCEEDED", False), ("FAILED", False), ("CANCELED", False),
])
def test_busy_means_a_job_that_has_not_ended(tmp_path, state, busy):
    path = _jobs_file(tmp_path / "jobs.json", _job(state=state))
    assert checks.main(["busy", "--jobs", str(path)]) == (0 if busy else 1)


@pytest.mark.parametrize(("jobs", "code"), [
    ([_job(hours_ago=0.1)], 0),
    ([_job(hours_ago=5.9)], 0),
    ([_job(hours_ago=6.1)], 1),
    ([_job(hours_ago=30), _job(hours_ago=2)], 0),          # the newest one counts, in any order
    ([_job(operation="PLAN", hours_ago=0.1)], 1),          # only apply jobs count
    ([_job(operation="PLAN", hours_ago=0.1), _job(hours_ago=8)], 1),
    ([], 1),                                               # `oci` prints nothing for an empty list
])
def test_the_watchdog_counts_apply_jobs_in_the_last_6_hours(tmp_path, jobs, code):
    path = _jobs_file(tmp_path / "jobs.json", *jobs)
    assert checks.main(["recent-apply", "--jobs", str(path), "--hours", "6"], now=NOW) == code


@pytest.mark.parametrize("text", ["not json", "{}", '{"data": [{"operation": "APPLY"}]}', "[]"])
def test_an_unreadable_job_list_is_an_error_not_a_pass(tmp_path, text):
    path = tmp_path / "jobs.json"
    path.write_text(text, encoding="utf-8")
    assert checks.main(["recent-apply", "--jobs", str(path), "--hours", "6"], now=NOW) == 2


# ---- the workflow's steps, run in bash with a fake `oci` --------------------------------------------------------------

FAKES = """
oci() {
  case "$2 $3" in
    "job create-apply-job") cat "$FAKE_ERROR" >&2; return 1 ;;
    "job list") cat "$FAKE_JOBS"; return 0 ;;
  esac
  return 99
}
python3() { "$FAKE_PYTHON" "$@"; }
"""


def _bash() -> str:
    # On Windows `bash` on PATH may be the WSL launcher; Git's own bash is the one that works with Windows paths.
    if os.name == "nt":
        git = shutil.which("git")
        found = [p / "bin" / "bash.exe" for p in Path(git).parents if (p / "bin" / "bash.exe").exists()] if git else []
        bash = str(found[0]) if found else None
    else:
        bash = shutil.which("bash")
    if bash is None:
        pytest.skip("opt-in: no bash on this machine")
    return bash


def _run_step(tmp_path: Path, step_name: str, error: str = "", jobs: tuple[dict, ...] = ()):
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["retry"]["steps"]
    script = next(step["run"] for step in steps if step.get("name", "").startswith(step_name))
    (tmp_path / "error.txt").write_text(error, encoding="utf-8")
    _jobs_file(tmp_path / "fake-jobs.json", *jobs)
    _jobs_file(tmp_path / "jobs.json", *jobs)   # what the preflight left behind
    env = dict(
        os.environ, OCI_WORK=tmp_path.as_posix(), OCI_STACK_ID="stack", GITHUB_RUN_ID="1",
        GITHUB_OUTPUT=(tmp_path / "output").as_posix(), GITHUB_STEP_SUMMARY=(tmp_path / "summary").as_posix(),
        FAKE_ERROR=(tmp_path / "error.txt").as_posix(), FAKE_JOBS=(tmp_path / "fake-jobs.json").as_posix(),
        FAKE_PYTHON=Path(sys.executable).as_posix(),
    )
    done = subprocess.run(
        [_bash(), "--noprofile", "--norc", "-eo", "pipefail", "-c", FAKES + script],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=120)
    read = lambda name: (tmp_path / name).read_text(encoding="utf-8") if (tmp_path / name).exists() else ""
    return done.returncode, done.stdout, read("output"), read("summary")


def test_a_rate_limit_is_a_notice_and_a_summary_line_and_green(tmp_path):
    code, log, output, summary = _run_step(tmp_path, "Apply the stack", _error(429, "TooManyRequests"))
    assert code == 0, log
    assert "::notice title=Rate limited by Oracle::" in log and "::error" not in log
    assert "result=ratelimited" in output and "job_created" not in output
    assert "429 TooManyRequests" in summary
    assert "ocid1" not in log + summary


def test_a_409_with_a_job_running_is_green(tmp_path):
    code, log, output, summary = _run_step(
        tmp_path, "Apply the stack", _error(409, "IncorrectState"), (_job(state="IN_PROGRESS"),))
    assert code == 0, log
    assert "::notice title=Stack busy::" in log
    assert "result=busy" in output and "job_created" not in output
    assert "already running" in summary


def test_a_409_with_no_job_running_stays_red(tmp_path):
    code, log, _, _ = _run_step(tmp_path, "Apply the stack", _error(409, "IncorrectState"), (_job(state="FAILED"),))
    assert code == 1
    assert "::error title=Could not create the apply job::HTTP status: 409, code: IncorrectState" in log


@pytest.mark.parametrize("error", [_error(500, "InternalServerError"), _error(401, "NotAuthenticated"), "timed out"])
def test_every_other_create_error_stays_red_even_with_a_job_running(tmp_path, error):
    code, log, _, _ = _run_step(tmp_path, "Apply the stack", error, (_job(state="IN_PROGRESS"),))
    assert code == 1
    assert "::error title=Could not create the apply job::" in log


def test_the_watchdog_step_is_green_after_a_recent_apply_job_and_red_without_one(tmp_path):
    now = dt.datetime.now(dt.UTC)
    code, log, _, _ = _run_step(tmp_path, "Watchdog", jobs=(_job(hours_ago=1, now=now),))
    assert code == 0, log
    code, log, _, _ = _run_step(tmp_path, "Watchdog", jobs=(_job(hours_ago=7, now=now),))
    assert code == 1
    assert "::error title=No apply job in 6 hours::" in log
