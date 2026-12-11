"""What the OCI VM retry does with Oracle's answers: quiet on a rate limit or a running job, red on everything else,
and red when 6 attempts in a row (this one and the 5 before) were all refused or throttled.

The script is tested directly; the workflow's own "Apply the stack" and watchdog steps are run in bash with a fake
`oci` and a fake `gh`. Nothing here talks to Oracle or GitHub. No market data needed.
"""
from __future__ import annotations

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


def _error(status: int, code: str) -> str:
    body = {"code": code, "message": "ocid1.example.oc1..secret", "status": status}
    return "ServiceError:\n" + json.dumps(body, indent=4) + "\n"


def _job(state: str = "FAILED", operation: str = "APPLY") -> dict:
    return {"lifecycle-state": state, "operation": operation, "time-created": "2026-12-11T11:00:00+00:00"}


def _run(run_id: int, conclusion: str = "success", refused: bool = True) -> dict:
    """A finished run as the watchdog reads it. `refused`: its "Attempt refused" step ran (a skipped step otherwise)."""
    steps = [
        {"name": "Apply the stack", "conclusion": "success"},
        {"name": checks.REFUSED_STEP, "conclusion": "success" if refused else "skipped"},
        {"name": "Open the issue and disable this workflow", "conclusion": "skipped"},
    ]
    return {"id": run_id, "conclusion": conclusion, "steps": steps}


def _runs_file(path: Path, *runs: dict) -> Path:
    path.write_text("".join(json.dumps(run) + "\n" for run in runs), encoding="utf-8")
    return path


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


def test_a_refusal_is_a_green_run_that_completed_the_refused_step():
    assert checks.was_refused(_run(1))
    assert not checks.was_refused(_run(1, refused=False))            # a job was created, or Oracle was out of capacity
    assert not checks.was_refused(_run(1, conclusion="failure"))     # a red run is not a quiet refusal


@pytest.mark.parametrize(("runs", "streak"), [
    ([], 0),
    ([_run(9), _run(8), _run(7)], 3),
    ([_run(9), _run(8, refused=False), _run(7), _run(6)], 1),        # a created job ends it, whatever came before
    ([_run(9, "failure"), _run(8), _run(7)], 0),                    # so does a red run
    ([_run(9), _run(8, "cancelled", refused=False), _run(7)], 2),    # a cancelled run made no attempt: passed over
    ([_run(8), _run(9), _run(7, refused=False)], 2),                # newest first, by id, whatever the file order
    ([_run(9), _run(8, "skipped", refused=False), _run(7, refused=False)], 1),
])
def test_the_streak_counts_refused_attempts_newest_first(runs, streak):
    assert checks.refused_streak(runs) == streak


@pytest.mark.parametrize(("earlier", "code"), [
    (5, 0),         # this run + 5 earlier = 6 in a row
    (6, 0),
    (4, 1),         # 5 in a row is not yet enough
    (0, 1),
])
def test_the_watchdog_trips_at_5_earlier_refusals_in_a_row(tmp_path, earlier, code):
    runs = [_run(100 - i) for i in range(earlier)] + [_run(50, refused=False)]
    path = _runs_file(tmp_path / "runs.ndjson", *runs)
    assert checks.main(["refused-streak", "--runs", str(path), "--need", "5"]) == code


def test_few_runs_do_not_trip_it_so_a_night_with_the_laptop_off_is_fine(tmp_path):
    path = _runs_file(tmp_path / "runs.ndjson", _run(3), _run(2))
    assert checks.main(["refused-streak", "--runs", str(path), "--need", "5"]) == 1


@pytest.mark.parametrize("text", ["not json\n", '{"id": 1}\n', '[1, 2]\n'])
def test_an_unreadable_run_list_is_an_error_not_a_pass(tmp_path, text):
    path = tmp_path / "runs.ndjson"
    path.write_text(text, encoding="utf-8")
    assert checks.main(["refused-streak", "--runs", str(path), "--need", "5"]) == 2


def test_an_unreadable_job_list_is_an_error_not_a_pass(tmp_path):
    path = tmp_path / "jobs.json"
    path.write_text("not json", encoding="utf-8")
    assert checks.main(["busy", "--jobs", str(path)]) == 2


# ---- the workflow's steps, run in bash with a fake `oci` --------------------------------------------------------------

FAKES = """
oci() {
  case "$2 $3" in
    "job create-apply-job") cat "$FAKE_ERROR" >&2; return 1 ;;
    "job list") cat "$FAKE_JOBS"; return 0 ;;
  esac
  return 99
}
gh() {
  case "$1" in
    run) cat "$FAKE_RUNLIST"; return 0 ;;
    api) id="${2%/jobs}"; id="${id##*/}"; cat "$FAKE_RUNS_DIR/$id.json" 2> /dev/null || return 1 ;;
  esac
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


def _run_step(
    tmp_path: Path, step_name: str, error: str = "", jobs: tuple[dict, ...] = (), runs: tuple[dict, ...] = (),
):
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["retry"]["steps"]
    script = next(step["run"] for step in steps if step.get("name", "").startswith(step_name))
    (tmp_path / "error.txt").write_text(error, encoding="utf-8")
    _jobs_file(tmp_path / "fake-jobs.json", *jobs)
    _jobs_file(tmp_path / "jobs.json", *jobs)   # what the preflight left behind
    (tmp_path / "fake-runs").mkdir(exist_ok=True)
    for run in runs:                            # what `gh` would say about earlier runs
        (tmp_path / "fake-runs" / f"{run['id']}.json").write_text(json.dumps(run) + "\n", encoding="utf-8")
    (tmp_path / "fake-runlist.txt").write_text("".join(f"{r['id']} {r['conclusion']}\n" for r in runs), encoding="utf-8")
    env = dict(
        os.environ, OCI_WORK=tmp_path.as_posix(), OCI_STACK_ID="stack", GITHUB_RUN_ID="1", GITHUB_REPOSITORY="owner/repo",
        FAKE_RUNLIST=(tmp_path / "fake-runlist.txt").as_posix(), FAKE_RUNS_DIR=(tmp_path / "fake-runs").as_posix(),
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


def test_a_rate_limit_and_a_busy_stack_mark_the_attempt_as_refused(tmp_path):
    _, _, output, _ = _run_step(tmp_path, "Apply the stack", _error(429, "TooManyRequests"))
    assert "refused=true" in output
    _, _, output, _ = _run_step(tmp_path, "Apply the stack", _error(409, "IncorrectState"), (_job(state="IN_PROGRESS"),))
    assert "refused=true" in output


def test_a_409_that_is_not_a_running_job_does_not_mark_it_refused(tmp_path):
    _, _, output, _ = _run_step(tmp_path, "Apply the stack", _error(409, "IncorrectState"), (_job(state="FAILED"),))
    assert "refused" not in output


def test_the_watchdog_step_is_red_after_5_earlier_refusals_in_a_row(tmp_path):
    code, log, _, _ = _run_step(tmp_path, "Watchdog", runs=tuple(_run(100 - i) for i in range(5)))
    assert code == 1
    assert "::error title=6 refused attempts in a row::" in log


def test_the_watchdog_step_is_green_when_a_job_was_created_among_them(tmp_path):
    runs = (_run(100), _run(99), _run(98, refused=False), _run(97), _run(96), _run(95))
    code, log, _, _ = _run_step(tmp_path, "Watchdog", runs=runs)
    assert code == 0, log
    assert "::error" not in log


def test_the_watchdog_step_is_green_with_no_history(tmp_path):
    code, log, _, _ = _run_step(tmp_path, "Watchdog")
    assert code == 0, log


def test_the_watchdog_step_warns_and_stays_green_if_it_cannot_read_the_history(tmp_path):
    runs = tuple(_run(100 - i) for i in range(5))
    _run_step(tmp_path, "Watchdog", runs=runs)           # lays the files down
    (tmp_path / "fake-runs" / "98.json").unlink()             # one run's steps cannot be fetched
    steps = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["retry"]["steps"]
    script = next(step["run"] for step in steps if step.get("name", "").startswith("Watchdog"))
    env = dict(
        os.environ, OCI_WORK=tmp_path.as_posix(), GITHUB_REPOSITORY="owner/repo",
        FAKE_RUNLIST=(tmp_path / "fake-runlist.txt").as_posix(), FAKE_RUNS_DIR=(tmp_path / "fake-runs").as_posix(),
        FAKE_PYTHON=Path(sys.executable).as_posix(),
    )
    done = subprocess.run(
        [_bash(), "--noprofile", "--norc", "-eo", "pipefail", "-c", FAKES + script],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=120)
    assert done.returncode == 0, done.stdout
    assert "::warning title=Watchdog could not read the run history::" in done.stdout
