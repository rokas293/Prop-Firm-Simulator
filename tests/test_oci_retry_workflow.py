"""The OCI VM retry workflow keeps its promises: it can create only by applying the stack, and it never logs secrets.

Static checks on .github/workflows/oci-vm-retry.yml (docs/infra/oci-retry.md); nothing here talks to Oracle. No market data needed.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts import oci_retry_checks as checks

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "oci-vm-retry.yml"
SECRETS = {"OCI_CLI_USER", "OCI_CLI_TENANCY", "OCI_CLI_FINGERPRINT", "OCI_CLI_REGION", "OCI_CLI_KEY_CONTENT", "OCI_STACK_ID"}
# Every `oci` call the workflow may make. Reads, plus the one apply on the stack.
READ_ONLY = {
    "resource-manager stack get",
    "resource-manager stack get-stack-tf-config",
    "resource-manager stack get-stack-tf-state",
    "resource-manager job list",
    "resource-manager job get",
    "resource-manager job get-job-logs-content",
    "compute instance list",
}
MUTATING = {"resource-manager job create-apply-job"}


def _doc() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _run_text() -> str:
    steps = _doc()["jobs"]["retry"]["steps"]
    return "\n".join(step["run"] for step in steps if "run" in step)


def _oci_calls() -> list[tuple[str, str]]:
    """(subcommand, whole line) for every `oci <group> <resource> <verb>` outside comments."""
    calls = []
    for line in _run_text().splitlines():
        if line.lstrip().startswith("#"):
            continue
        for match in re.finditer(r"(?<![\w-])oci ([a-z][a-z-]*(?: [a-z][a-z-]*){2})(?![\w-])", line):
            calls.append((match.group(1), line))
    return calls


def test_triggers_concurrency_permissions_and_timeout():
    doc = _doc()
    on = doc[True]   # YAML 1.1 reads the key `on` as True
    assert on["schedule"] == [{"cron": "*/10 * * * *"}]
    assert "workflow_dispatch" in on
    assert set(on) == {"schedule", "workflow_dispatch"}
    assert doc["concurrency"] == {"group": "oci-vm-retry", "cancel-in-progress": False}
    assert doc["permissions"] == {"contents": "read", "issues": "write", "actions": "write"}
    assert doc["jobs"]["retry"]["timeout-minutes"] == 18


def test_the_cli_is_pinned_and_no_third_party_action_runs():
    text = _run_text()
    assert re.search(r"pipx install oci-cli==\d+\.\d+\.\d+\b", text)
    uses = [step["uses"] for step in _doc()["jobs"]["retry"]["steps"] if "uses" in step]
    assert uses == ["actions/checkout@v7"], uses   # the only action; it fetches one script


def test_the_secrets_are_mapped_from_secrets_and_only_those():
    env = _doc()["jobs"]["retry"]["env"]
    for name in SECRETS:
        assert env[name] == "${{ secrets." + name + " }}"
    unknown = r"secrets\.(?!(?:" + "|".join(SECRETS) + r")\b)\w+"
    assert not re.findall(unknown, WORKFLOW.read_text(encoding="utf-8"))


def test_only_allowlisted_oci_calls_and_one_apply_on_the_stack():
    calls = _oci_calls()
    seen = {command for command, _ in calls}
    assert seen <= READ_ONLY | MUTATING, seen - (READ_ONLY | MUTATING)
    assert seen >= {"resource-manager stack get", "resource-manager job create-apply-job", "compute instance list"}
    applies = [line for command, line in calls if command in MUTATING]
    assert len(applies) == 1
    assert '--stack-id "$OCI_STACK_ID"' in applies[0]
    assert "--execution-plan-strategy AUTO_APPROVED" in applies[0]
    # Nothing else may create a compute resource or call the Oracle API by hand.
    assert not re.search(r"\b(launch|terraform|curl)\b", _run_text())


def test_nothing_that_would_print_a_secret_or_an_id():
    text = _run_text()
    assert not re.search(r"\bset\s+-[a-z]*x", text), "set -x would echo every command and expansion"
    assert "--debug" not in text
    assert "env | " not in text and "printenv" not in text
    # Raw oci output is only ever redirected to files, never left on stdout/stderr (it carries OCIDs and request URLs).
    for command, line in _oci_calls():
        if command == "resource-manager job get-job-logs-content":
            assert "| jq" in line or ">" in line, line
            continue
        assert ">" in line or "| jq" in line or "if " in line or "||" in line or "&&" in line, f"unredirected oci call: {line.strip()}"
    # Derived ids are masked at the moment they are read.
    for derived in ("compartment", "job_id", "name"):
        assert re.search(r"::add-mask::\$" + derived + r"\b", text), f"{derived} is not masked"


def test_a_created_vm_disables_the_workflow_and_the_issue_has_no_address():
    steps = _doc()["jobs"]["retry"]["steps"]
    final = steps[-1]
    assert final["if"] == "steps.apply.outputs.result == 'created'"
    assert "gh workflow disable oci-vm-retry.yml" in final["run"]
    assert 'gh issue create --title "Oracle VM created"' in final["run"]
    body = final["run"].split("body=", 1)[1].split('gh issue create', 1)[0]
    assert "Oracle console" in body
    assert not re.search(r"ocid|public_ip|\$OCI_|\$\{\{", body, re.IGNORECASE)


def test_the_instance_name_is_not_hard_coded():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "jenkins-vm" not in text
    assert "scripts/oci_instance_name.py" in text


def test_each_run_starts_with_a_random_delay():
    first = _doc()["jobs"]["retry"]["steps"][0]
    assert first["run"] == 'sleep "$((RANDOM % 91))"'


def test_the_helper_scripts_are_checked_out():
    checkout = next(step for step in _doc()["jobs"]["retry"]["steps"] if "uses" in step)
    assert checkout["with"]["sparse-checkout"].split() == ["scripts/oci_instance_name.py", "scripts/oci_retry_checks.py"]


def test_the_watchdog_runs_only_after_a_refused_attempt():
    steps = _doc()["jobs"]["retry"]["steps"]
    names = [step.get("name", "") for step in steps]
    marker, watchdog = steps[-3], steps[-2]
    assert marker["name"] == checks.REFUSED_STEP and marker["id"] == "refused"      # later runs look for this name
    assert marker["if"] == "steps.preflight.outputs.refused == 'true' || steps.apply.outputs.refused == 'true'"
    assert watchdog["name"].startswith("Watchdog")
    assert watchdog["if"] == "steps.refused.outcome == 'success'"
    assert names.index("Apply the stack") < names.index(marker["name"])
    assert "refused-streak --runs" in watchdog["run"] and "need=5" in watchdog["run"]
    assert "recent-apply" not in watchdog["run"]
    preflight = next(step for step in steps if step.get("id") == "preflight")["run"]
    assert "vm_exists=true" in preflight and "refused=true" in preflight
    apply = next(step for step in steps if step.get("id") == "apply")["run"]
    assert apply.count("refused=true") == 2
    assert apply.index("create-apply-job") < apply.index("job_created=true")
