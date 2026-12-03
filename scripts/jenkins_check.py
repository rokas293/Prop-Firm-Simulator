"""Check a running propbt Jenkins over its HTTP API (stdlib only). Used by the CI job "Jenkins" and by hand.

  python scripts/jenkins_check.py config   # admin login works, anonymous is refused, job + shared library + agent node
                                           # came from JCasC, the controller has 0 executors, the agent is online
  python scripts/jenkins_check.py lint     # the Jenkinsfile passes Jenkins's own declarative-pipeline validator
  python scripts/jenkins_check.py build    # run the `propbt` job once and wait; exit 0 only on SUCCESS on the agent

Environment: JENKINS_ADMIN_PASSWORD (required), JENKINS_ADMIN_ID (default admin), JENKINS_URL (default http://127.0.0.1:8081).
"""
from __future__ import annotations

import base64
import http.cookiejar
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = os.environ.get("JENKINS_URL", "http://127.0.0.1:8081").rstrip("/")
USER = os.environ.get("JENKINS_ADMIN_ID", "admin")
PASSWORD = os.environ.get("JENKINS_ADMIN_PASSWORD", "")
AGENT = "propbt-agent"                       # jenkins/casc.yaml
LABEL = "propbt"                             # what the Jenkinsfile asks for
RAN_ON_AGENT = f"Running on {AGENT} in /home/jenkins/agent/workspace/"   # printed by the pipeline's node step


class Jenkins:
    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        token = base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
        self.auth = {"Authorization": f"Basic {token}"}
        self._crumb: dict[str, str] | None = None

    def crumb(self) -> dict[str, str]:
        if self._crumb is None:
            data = json.loads(self.get("/crumbIssuer/api/json"))
            self._crumb = {data["crumbRequestField"]: data["crumb"]}
        return self._crumb

    def request(self, path: str, data: dict[str, str] | None = None, *, with_headers: bool = False):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        headers = dict(self.auth)
        if data is not None:
            headers.update(self.crumb())
        req = urllib.request.Request(URL + path, data=body, headers=headers)
        with self.opener.open(req, timeout=60) as resp:
            text = resp.read().decode("utf-8", "replace")
            return (text, dict(resp.headers)) if with_headers else text

    def get(self, path: str) -> str:
        return self.request(path)

    def script(self, groovy: str) -> str:
        return self.request("/scriptText", {"script": groovy})


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def wait_for_agent(j: Jenkins, timeout_s: int = 180) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if not json.loads(j.get(f"/computer/{AGENT}/api/json?tree=offline"))["offline"]:
            return
        time.sleep(5)
    fail(f"the agent {AGENT} did not come online within {timeout_s} s")


def check_config(j: Jenkins) -> None:
    try:
        urllib.request.urlopen(URL + "/api/json", timeout=30)
        fail("anonymous access to /api/json was allowed")
    except urllib.error.HTTPError as err:
        if err.code != 403:
            fail(f"anonymous /api/json gave HTTP {err.code}, expected 403")
    wait_for_agent(j)
    out = j.script("""
import jenkins.model.Jenkins
import org.jenkinsci.plugins.workflow.libs.GlobalLibraries
import hudson.triggers.SCMTrigger
def jenkins = Jenkins.get()
def job = jenkins.getItemByFullName('propbt')
println 'job=' + (job == null ? 'MISSING' : job.getClass().getSimpleName())
println 'poll=' + (job == null ? '' : job.getTriggers().values().findAll { it instanceof SCMTrigger }.collect { it.spec })
println 'libraries=' + GlobalLibraries.get().libraries.collect { it.name + '@' + it.defaultVersion }
println 'executors=' + jenkins.numExecutors
println 'tcpAgentPort=' + jenkins.slaveAgentPort
def node = jenkins.getNode('propbt-agent')
println 'agent=' + (node == null ? 'MISSING' : node.getClass().getSimpleName())
println 'agentLabel=' + node?.labelString
println 'agentExecutors=' + node?.numExecutors
println 'launcher=' + node?.launcher?.getClass()?.getSimpleName()
println 'online=' + jenkins.getComputer('propbt-agent')?.isOnline()
println 'plugins=' + jenkins.pluginManager.plugins.size()
""")
    print(out.strip())
    facts = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
    if facts.get("job") != "WorkflowJob":
        fail("the pipeline job `propbt` was not created from JCasC")
    if "H/" not in facts.get("poll", ""):
        fail("the job does not poll the repository")
    if not facts.get("libraries", "").startswith("[propbt-lib@"):
        fail("the shared library propbt-lib was not created from JCasC")
    if facts.get("executors") != "0":
        fail("the controller must have 0 executors")
    if facts.get("agent") != "DumbSlave" or facts.get("agentLabel") != LABEL or facts.get("launcher") != "JNLPLauncher":
        fail(f"the inbound agent {AGENT} with label {LABEL} was not created from JCasC")
    if facts.get("tcpAgentPort") != "-1":
        fail("the TCP agent port must be closed: with it closed, an online agent is connected over WebSocket")
    if facts.get("online") != "true":
        fail(f"the agent {AGENT} is not online")
    print("config OK: job, shared library and agent came from jenkins/ alone; 0 controller executors; agent online")


def check_lint(j: Jenkins) -> None:
    text = (ROOT / "Jenkinsfile").read_text(encoding="utf-8")
    out = j.request("/pipeline-model-converter/validate", {"jenkinsfile": text}).strip()
    print(out)
    if "successfully validated" not in out:
        fail("Jenkins's declarative validator rejected the Jenkinsfile")


def run_build(j: Jenkins, timeout_s: int) -> None:
    _, headers = j.request("/job/propbt/build", {}, with_headers=True)
    queue = headers.get("Location", "").rstrip("/")
    if not queue:
        fail("no queue item returned for the build")
    queue_path = urllib.parse.urlparse(queue).path
    deadline = time.time() + timeout_s
    number = None
    while number is None and time.time() < deadline:
        item = json.loads(j.get(f"{queue_path}/api/json"))
        number = (item.get("executable") or {}).get("number")
        time.sleep(3)
    if number is None:
        fail("the build never left the queue")
    print(f"build #{number} started")
    last = ""
    while time.time() < deadline:
        data = json.loads(j.get(f"/job/propbt/{number}/api/json?tree=building,result"))
        if not data["building"]:
            break
        time.sleep(15)
    log = j.get(f"/job/propbt/{number}/consoleText")
    Path("jenkins-build.log").write_text(log, encoding="utf-8")
    result = data.get("result")
    print("\n".join(log.splitlines()[-40:]))
    try:
        tests = json.loads(j.get(f"/job/propbt/{number}/testReport/api/json?tree=passCount,failCount,skipCount"))
        print(f"JUnit: {tests}")
        if not tests.get("passCount"):
            fail("the build recorded no passing tests")
        last = f", {tests['passCount']} passed, {tests['failCount']} failed, {tests['skipCount']} skipped"
    except urllib.error.HTTPError:
        pass
    if result != "SUCCESS":
        fail(f"build #{number} finished {result} (full log in jenkins-build.log)")
    if RAN_ON_AGENT not in log:
        fail(f"build #{number} did not report {RAN_ON_AGENT!r}")
    print(f"build #{number} SUCCESS on {AGENT}{last}")


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ("config", "lint", "build"):
        print(__doc__)
        return 2
    if not PASSWORD:
        fail("JENKINS_ADMIN_PASSWORD is not set")
    j = Jenkins()
    {"config": check_config, "lint": check_lint, "build": lambda jk: run_build(jk, 3000)}[argv[1]](j)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
