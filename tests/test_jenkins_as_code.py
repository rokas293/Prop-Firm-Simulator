"""The Jenkins-as-code files (jenkins/, Jenkinsfile, vars/, .devcontainer/, scripts/jenkins-up.sh) are consistent.

Nothing here boots Jenkins (the CI job "Jenkins image" does that); it keeps the files honest between boots: plugins
pinned, no secret in git, the UI on loopback, the Jenkinsfile running the same selections as .github/workflows/ci.yml.
No market data needed.
"""
from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
JENKINS = ROOT / "jenkins"
JENKINSFILE = ROOT / "Jenkinsfile"
LIBRARY = ROOT / "vars" / "pythonTests.groovy"
REQUIRED_PLUGINS = {
    "configuration-as-code", "job-dsl", "workflow-aggregator", "git", "github", "docker-workflow", "junit", "timestamper",
}
TEXT_FILES = [
    JENKINS / "Dockerfile", JENKINS / "casc.yaml", JENKINS / "docker-compose.yml", JENKINS / "env.example",
    JENKINS / "plugins.txt", JENKINS / "plugins.lock.txt", JENKINSFILE, LIBRARY,
    ROOT / "scripts" / "jenkins-up.sh", ROOT / ".devcontainer" / "devcontainer.json", ROOT / ".devcontainer" / "Dockerfile",
]


def _pins(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name, sep, version = line.partition(":")
            assert sep and version and version != "latest", f"{path.name}: {line!r} is not id:version"
            assert name not in pins, f"{path.name}: {name} twice"
            pins[name] = version
    return pins


# ---- plugins --------------------------------------------------------------------------------------------------

def test_the_direct_plugins_are_exactly_the_required_ones_and_pinned():
    assert set(_pins(JENKINS / "plugins.txt")) == REQUIRED_PLUGINS


def test_the_lock_pins_every_direct_plugin_to_the_same_version():
    direct, lock = _pins(JENKINS / "plugins.txt"), _pins(JENKINS / "plugins.lock.txt")
    assert set(direct) <= set(lock)
    assert {n: lock[n] for n in direct} == direct, "regenerate: python scripts/jenkins_plugin_lock.py"


# ---- secrets, ports, volumes ------------------------------------------------------------------------------------

def test_no_secret_is_written_in_the_jenkins_files():
    for path in (JENKINS / "casc.yaml", JENKINS / "docker-compose.yml", JENKINS / "env.example"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            m = re.search(r"(?i)(password|token|secret)\w*\s*[:=]\s*(.*)$", line)
            if m:
                value = m.group(2).strip().strip("\"'")
                assert value == "" or value.startswith("${"), f"{path.name}:{n} has a literal secret-looking value"
    assert not list(JENKINS.glob(".env*")) or all(p.name == ".env" for p in JENKINS.glob(".env*"))
    r = subprocess.run(["git", "check-ignore", "-q", "jenkins/.env"], cwd=ROOT, check=False)
    assert r.returncode == 0, "jenkins/.env must be git-ignored"


def test_casc_reads_the_admin_from_the_environment_and_shuts_anonymous_out():
    casc = yaml.safe_load((JENKINS / "casc.yaml").read_text(encoding="utf-8"))
    user = casc["jenkins"]["securityRealm"]["local"]["users"][0]
    assert user["password"] == "${JENKINS_ADMIN_PASSWORD}"
    assert casc["jenkins"]["securityRealm"]["local"]["allowsSignup"] is False
    assert casc["jenkins"]["authorizationStrategy"]["loggedInUsersCanDoAnything"]["allowAnonymousRead"] is False
    lib = casc["unclassified"]["globalLibraries"]["libraries"][0]
    assert lib["name"] == "propbt-lib" and "${PROPBT_BRANCH" in lib["defaultVersion"]
    script = casc["jobs"][0]["script"]
    assert "pipelineJob('propbt')" in script and "scriptPath('Jenkinsfile')" in script
    assert re.search(r"scm\('H/\d+ \* \* \* \*'\)", script), "the job polls: a Codespace cannot receive webhooks"


def test_compose_keeps_the_ui_on_loopback_with_a_named_home_volume():
    compose = yaml.safe_load((JENKINS / "docker-compose.yml").read_text(encoding="utf-8"))
    svc = compose["services"]["jenkins"]
    assert all(str(p).startswith("127.0.0.1:") for p in svc["ports"]), svc["ports"]
    assert "jenkins_home:/var/jenkins_home" in svc["volumes"] and "jenkins_home" in compose["volumes"]
    assert "/var/run/docker.sock:/var/run/docker.sock" in svc["volumes"]
    assert not svc.get("privileged")
    assert "${JENKINS_ADMIN_PASSWORD:?" in svc["environment"]["JENKINS_ADMIN_PASSWORD"]


# ---- the image ----------------------------------------------------------------------------------------------------

def test_the_image_pins_the_same_toolchain_as_the_project():
    docker = (JENKINS / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM jenkins/jenkins:\d+\.\d+\.\d+-lts-jdk21$", docker, re.MULTILINE)
    backend = (ROOT / "docker" / "backend.Dockerfile").read_text(encoding="utf-8")
    uv = re.search(r"ghcr\.io/astral-sh/uv:([\d.]+)", backend).group(1)
    assert f"ghcr.io/astral-sh/uv:{uv} AS uv" in docker
    assert f"uv=={uv}" in (ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    python = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    assert f"uv python install {python}" in docker
    node = (ROOT / ".nvmrc").read_text(encoding="utf-8").strip()
    assert re.search(rf"^FROM node:{node}\.\d+\.\d+-bookworm-slim AS node$", docker, re.MULTILINE)
    assert "plugins.lock.txt" in docker and "casc.yaml" in docker


def test_the_devcontainer_has_docker_python_311_and_node_22():
    text = (ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8")
    cfg = json.loads(re.sub(r"(?m)^\s*//.*$", "", text))
    assert "image" not in cfg and cfg["build"]["dockerfile"] == "Dockerfile"
    docker = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
    assert "FROM mcr.microsoft.com/devcontainers/python:1-3.11-bookworm" in docker
    assert "yarn.list" in docker and "apt-get update" in docker, "the base image's broken Yarn apt source must be removed"
    features = cfg["features"]
    assert any("docker-in-docker" in k for k in features)
    assert next(v for k, v in features.items() if "/node:" in k)["version"] == "22"
    assert 8081 in cfg["forwardPorts"]
    assert "visibility" not in json.dumps(cfg["portsAttributes"]), "the forwarded port must stay private"


# ---- the Jenkinsfile ------------------------------------------------------------------------------------------------

def test_the_jenkinsfile_has_the_required_options_and_the_stages_in_order():
    text = JENKINSFILE.read_text(encoding="utf-8")
    assert text.lstrip().startswith("//") and "@Library('propbt-lib') _" in text
    for option in ("timeout(", "buildDiscarder(", "timestamps()", "disableConcurrentBuilds()"):
        assert option in text, option
    names = re.findall(r"^\s*stage\('([^']+)'\)", text, re.MULTILINE)
    order = ["Checkout", "Install", "Ruff", "Tests", "Python (no market data)", "Synthetic market tests",
             "Frontend (eslint + vitest + build)", "Build images", "Data-leak guard and layer scan", "Image size budget"]
    assert names == order
    # The same budget in both pipelines.
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    budget = r"scripts/check_image_size\.sh \S+ (\d+)"
    assert re.findall(budget, text) == re.findall(budget, ci) == ["600"]
    assert "script {" in text and "DECLARATIVE vs SCRIPTED" in text
    assert "docker image prune" in text and "deleteDir()" in text and "junit testResults" in text


def _jenkins_selections() -> set[tuple[tuple[str, ...], str, bool, bool]]:
    out = set()
    for call in re.findall(r"pythonTests\((.*?)\)\s*$", JENKINSFILE.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL):
        flat = re.sub(r"\s+", " ", call)
        marker = re.search(r"marker: '([^']+)'", flat).group(1)
        paths = tuple(re.findall(r"'([^']+)'", (re.search(r"paths: \[(.*?)\]", flat) or [None, ""])[1]))
        out.add((paths, marker, "--synthetic-market" in flat, "emptyData: true" in flat))
    return out


def _ci_selections() -> set[tuple[tuple[str, ...], str, bool, bool]]:
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    out = set()
    for job in ci["jobs"].values():
        for step in job["steps"]:
            run = step.get("run", "")
            if "pytest" not in run:
                continue
            tokens = shlex.split(run)
            rest = tokens[tokens.index("pytest") + 1:]
            marker = rest[rest.index("-m") + 1]
            paths, skip = [], False
            for i, tok in enumerate(rest):
                if skip:
                    skip = False
                elif tok in ("-m", "-p"):
                    skip = True
                elif not tok.startswith("-") and rest[i - 1] != "-m":
                    paths.append(tok)
            out.add((tuple(paths), marker, "--synthetic-market" in rest, marker == "not needs_data"))
    return out


def test_the_jenkinsfile_runs_the_same_pytest_selections_as_github_actions():
    assert _jenkins_selections() == _ci_selections()
    assert len(_jenkins_selections()) == 4


def test_the_library_step_has_the_arguments_the_jenkinsfile_passes():
    lib = LIBRARY.read_text(encoding="utf-8")
    assert "def call(Map cfg" in lib and "PROPBT_ALLOW_SKIPS" in lib and "--no-sync" in lib
    used = set(re.findall(r"\b(name|paths|marker|extraArgs|emptyData):", JENKINSFILE.read_text(encoding="utf-8")))
    assert used <= {"name", "paths", "marker", "extraArgs", "emptyData"}
    for key in used:
        assert f"cfg.{key}" in lib, key


# ---- the script and line endings ------------------------------------------------------------------------------------

def test_the_start_script_is_valid_bash():
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("opt-in: no bash on this machine")
    r = subprocess.run([bash, "-n", str(ROOT / "scripts" / "jenkins-up.sh")], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def test_everything_that_runs_on_linux_has_lf_line_endings():
    for path in TEXT_FILES:
        assert b"\r" not in path.read_bytes(), f"{path.relative_to(ROOT)} has CR line endings"
