# Jenkins as code

A self-hosted Jenkins that runs the same checks as `.github/workflows/ci.yml`, defined entirely in this repository so
it can be rebuilt from nothing. **GitHub Actions stays the merge gate**; this is the learning/deployment track of v0.2.

| file | what it is |
|---|---|
| `Jenkinsfile` | the declarative pipeline (repo root) |
| `vars/pythonTests.groovy` | the shared-library step the Jenkinsfile calls (repo root, because a library needs `vars/` at its root) |
| `jenkins/Dockerfile` | the **controller**: Jenkins LTS (JDK 21) and the plugins, nothing else. amd64 and arm64 |
| `jenkins/agent.Dockerfile` | the **agent** (`jenkins/inbound-agent`): uv, Python 3.11, Node 22, git, Docker CLI/buildx/compose. amd64 and arm64 |
| `jenkins/init.groovy.d/agent-secret.groovy` | on every start, hands the agent its secret through a private volume |
| `jenkins/plugins.txt`, `plugins.lock.txt` | the 8 plugins pinned; the lock pins every dependency too (`python scripts/jenkins_plugin_lock.py`) |
| `jenkins/casc.yaml` | JCasC: 0 controller executors, the node `propbt-agent` (label `propbt`), admin user, shared library `propbt-lib`, the `propbt` pipeline job (polls every ~5 min) |
| `jenkins/docker-compose.yml` | controller + agent, named volumes, the Docker socket on the agent only, UI on `127.0.0.1` only |
| `.devcontainer/devcontainer.json` | Codespace: Docker-in-Docker, Python 3.11, Node 22, port 8081 forwarded |
| `scripts/jenkins-up.sh` | one command: build, start, wait for the agent, print the URL |
| `scripts/jenkins_check.py` | HTTP checks used by CI (and by hand): config / lint / build |

## Design (why it looks like this)

```
browser ──127.0.0.1:8081──> controller (jenkins)  <──WebSocket── agent (propbt-agent)
                            0 executors                          1 executor, label propbt
                            jenkins_home                         workspaces + caches (agent_work)
                                   └── agent_secret volume ──ro──┘      └── /var/run/docker.sock ──> host Docker
```

- **The controller has 0 executors.** It schedules, serves the UI, polls git and loads the shared library; it runs no
  build step. So a build cannot casually read or damage `JENKINS_HOME` (credentials, job config, history) or the
  controller process; a test suite that eats the memory takes down the agent's container, not Jenkins; the toolchain
  changes without rebuilding or restarting the controller; and a second agent is more of the same, not a redesign.
- **It is not a security boundary.** The agent holds the host's Docker socket, which is root-equivalent on the machine:
  a hostile build could start a container that mounts the controller's volumes. Run only code you trust. So also: the UI
  is bound to loopback, the Codespace port stays **Private**, and there is a login with no anonymous read. Never make
  port 8081 public.
- **One permanent inbound agent.** The workspace lives inside the agent (the `agent_work` volume). `docker build` sends
  its context to the daemon through the socket, so the host never has to see that path. A bind mount of a workspace
  directory would not work, and the pipeline uses none. The agent dials the controller over **WebSocket** on the normal
  HTTP port; the TCP agent port is closed.
- **The agent's secret.** Jenkins derives it from the controller's own key and the node name, so neither JCasC nor an
  environment variable can choose it. A start-up script on the controller writes it to the `agent_secret` volume, and the
  agent reads that file (`JENKINS_SECRET=@...`, mounted read-only). It is in no committed file and no environment
  variable, and the agent never sees the admin password. A wipe makes a new one.
- **Polling, not webhooks.** A Codespace cannot receive them. The job checks the branch about every 5 minutes.
- **No secrets in git.** The admin password comes from a Codespaces secret (or git-ignored `jenkins/.env`).
- **The job and the library follow one branch** (`PROPBT_BRANCH`, default: the branch you are on when you run the script),
  so a branch under review loads its own `Jenkinsfile` and `vars/`.
- **Jenkins mirrors CI, not copies it.** Same selections (a test guards that), same order. Not mirrored on purpose: the
  compose smoke test (the daemon is the host's, so a temp dir inside the agent is not what a bind mount would see) and
  the GitHub layer cache.
- **Disk (15 GB Codespace).** Images are tagged per build and removed afterwards, dangling images and old build cache are
  pruned, the workspace is deleted, `docker save` tars are deleted right after the scan. uv and npm caches stay in
  `agent_work`. `docker system df` is printed at the end of every build and by `jenkins-up.sh`.
- **The pipeline is slower on 2 cores** than on the Actions runners (the python engine suite alone is ~5 min on 4 cores,
  and three groups run in parallel). The timeout is `timeout(...)` at the top of the `Jenkinsfile`.

## Verified in a Codespace
- 2026-12-02: build `#1` finished **SUCCESS** on the earlier single-container setup (builds ran on the controller).
  Duration not recorded.
- The controller + agent setup and the wipe-and-reappear check (section F below) have **not** been run in a Codespace yet.
  So far they are proven only in the CI job **Jenkins (image, JCasC boot, full build)**.

## Upgrading from the single-container setup
Run `scripts/jenkins-up.sh --wipe`, then `scripts/jenkins-up.sh`. Without the wipe it also starts, but the old uv/npm
caches stay in `jenkins_home` and take disk for nothing. The wipe loses only the build history.

## Runbook: first start in a Codespace (click by click)

### A. One-time setup
1. On github.com click your avatar (top right) → **Settings** → **Codespaces** (left, under "Code, planning, and automation") → **New secret**.
2. Name `JENKINS_ADMIN_PASSWORD`, value a long password you will remember, **Repository access** → select `Prop-Firm-Simulator` → **Add secret**.
   (Skip this and the script generates one into `jenkins/.env` and prints it once.)
3. Optional: same page → **Default idle timeout** → 30 minutes, so a forgotten Codespace stops by itself.

### B. Create the Codespace
4. Open `https://github.com/rokas293/Prop-Firm-Simulator`. Click the branch selector and choose `main` (to try a branch under review, choose it).
5. Green **Code** button → **Codespaces** tab → the **⋯** (three dots) next to "+" → **New with options…**.
6. **Branch** the same one, **Machine type** `2-core` → **Create codespace**. A VS Code tab opens; wait until the bottom-right
   "Setting up your codespace" finishes (a few minutes: it installs Docker-in-Docker and Node 22).
7. In the bottom panel click the **TERMINAL** tab (View → Terminal if hidden). Check Docker is up: `docker info | head -3`
   should print server info, not an error. If it says it cannot connect, wait 30 s and retry.

### C. Start Jenkins
8. In the terminal: `scripts/jenkins-up.sh`
   You should see `branch: <your branch> ...`, then the two image builds (first time 5-10 min: base images, plugins,
   toolchain), the containers starting (the agent waits for the controller to be `Healthy`), then
   `waiting for the agent to connect...` and finally:
   ```
   Jenkins is up; the agent propbt-agent is online.
     open:  https://<codespace-name>-8081.app.github.dev/
     user:  admin
   ```
9. Click the **PORTS** tab (next to TERMINAL). Row **8081 / Jenkins**. Check the **Visibility** column says **Private**
   (right-click the row → Port Visibility → Private if not). Click the 🌐 globe icon in the *Local Address* column.
10. GitHub shows "You are about to access a development port". Click **Continue**. The Jenkins login appears.
11. Log in: user `admin`, password = your secret (or the one the script printed).

### D. Check that JCasC built everything
12. The dashboard lists the job **propbt**. (No builds yet. If the page looks empty, press F5.) **Manage Jenkins** → **Nodes**:
    **propbt-agent** is online with 1 executor; the **Built-In Node** has none.
13. **Manage Jenkins** → **System** → scroll to **Global Trusted Pipeline Libraries**: one entry, `propbt-lib`, default version = your branch.
14. **Manage Jenkins** → **Plugins** → **Installed plugins**: ~80, including *Configuration as Code*, *Job DSL*, *Pipeline*, *Git*, *GitHub*, *Docker Pipeline*, *JUnit*, *Timestamper*.
15. **Manage Jenkins** → **Configuration as Code** → **View Configuration** shows the config Jenkins is running.

### E. Run a build
16. Click **propbt** → **Build Now** (left). A build `#1` appears under *Builds*.
17. Click `#1` → **Console Output** (or **Pipeline Overview** for the stage view). Stages in order:
    Checkout → Install → Ruff → Tests (three branches in parallel) → Build images → Data-leak guard and layer scan →
    Image size budget. Near the top: `Running on propbt-agent in /home/jenkins/agent/workspace/propbt`.
18. Expected: ends with `Finished: SUCCESS`, a blue/green ball, **Test Result** (the JUnit files of the four pytest runs), **Last Successful Artifacts**
    (JUnit XML, `app/frontend/dist`). Expect 15-40 minutes on 2 cores the first time (later builds reuse the uv/npm caches).
19. In the terminal, `docker system df` should show only a few GB; the build removed its own images.

### F. Proof: wipe Jenkins and get it back from code alone
20. In the terminal: `scripts/jenkins-up.sh --wipe` → ends with "the volumes are deleted". Check: `docker volume ls` lists no
    `propbt-jenkins_...` volume.
21. Start again: `scripts/jenkins-up.sh` (fast: the images are cached). Reload the Jenkins tab and log in again.
22. Check: the **propbt** job is back, with **no build history**; **Manage Jenkins → System → Global Trusted Pipeline
    Libraries** shows `propbt-lib` again; **Manage Jenkins → Nodes** shows **propbt-agent** online. Nothing was configured
    by hand. Lost: the history and the uv/npm caches (the next build downloads them again).
23. **Build Now** once more → `Finished: SUCCESS`. That is the proof.

### G. Stop it
24. In the terminal `scripts/jenkins-up.sh --down` (keeps build history) — then **stop the Codespace**: bottom-left green
    **Codespaces** badge → **Stop Current Codespace**, or github.com/codespaces → **⋯** → **Stop codespace**. A running
    Codespace uses your free hours; the idle timeout (step 3) is the safety net.
25. Later: github.com/codespaces → your codespace → **Resume**, then `scripts/jenkins-up.sh` again (builds are cached).

### If something is red
Copy these into the chat: the failing stage's **Console Output** (last ~60 lines), and `scripts/jenkins-up.sh --logs`
(controller and agent; Ctrl-C to stop it) for startup problems.

## Everyday use
- Push to the branch; within ~5 minutes the job notices and builds. **Build Now** is immediate.
- Changed anything under `jenkins/` (config, plugins, Dockerfiles)? Re-run `scripts/jenkins-up.sh`: it rebuilds the images
  and recreates what changed; JCasC re-applies. Changed only `Jenkinsfile` or `vars/`? Nothing to restart.
- A new build tool goes into `jenkins/agent.Dockerfile`, never into the controller image.
- Change the plugin list: edit `jenkins/plugins.txt`, run `python scripts/jenkins_plugin_lock.py`, commit both.
- Pick another branch: `PROPBT_BRANCH=main scripts/jenkins-up.sh`.

## Moving to the Oracle ARM VM later
Same files, same commands: install Docker Engine + the compose plugin and git, clone the repo, put the admin password in
`jenkins/.env` (`JENKINS_ADMIN_PASSWORD=...`), run `scripts/jenkins-up.sh`. The UI is loopback-only, so reach it with an SSH
tunnel (`ssh -L 8081:127.0.0.1:8081 vm`) or Tailscale. Set `JENKINS_URL` to the address you use. Both images are built from
multi-arch bases and installs the Docker CLI for the machine's architecture; nothing in it names an architecture, but it
has only been proven on amd64 until the VM exists.

## Troubleshooting
- **"This codespace is in recovery mode"** (a banner, and a terminal in a bare container): the dev container failed to build, so
  GitHub started a plain fallback container. Nothing is lost; your files are intact.
  1. Command Palette (**Ctrl/Cmd+Shift+P**) → **Codespaces: View Creation Log**. Scroll to the first red error. Typical:
     an apt `NO_PUBKEY` / "repository is not signed" (a stale apt source in the base image; `.devcontainer/Dockerfile` removes the
     known one, Yarn), or a feature failing to download.
  2. In the terminal run `git pull` (the fix may already be on the branch). Check you are on the branch you meant: `git branch --show-current`.
  3. Command Palette → **Codespaces: Rebuild Container** (or **Full Rebuild Container** to also drop the Docker layer cache).
     Wait for the build, then continue with `scripts/jenkins-up.sh`.
  If it fails again, paste the last ~40 lines of the creation log. The CI job **Devcontainer** builds the same container on
  every push, so a red job there means the definition itself is broken, not your Codespace.
- **"No valid crumb was included in the request"**: the forwarding proxy and your browser session disagree. Reload, log out and in again,
  and open the exact URL `scripts/jenkins-up.sh` printed (another host name breaks the session's crumb).
- **A build waits for `propbt-agent`, or the script says the agent did not come online**: `scripts/jenkins-up.sh --logs`.
  The controller should print `agent secret for propbt-agent written` at start; the agent should print `Connected`.
  `scripts/jenkins-up.sh --down`, then `scripts/jenkins-up.sh`, restarts both.
- **`permission denied ... /var/run/docker.sock` in a build**: the agent container's group does not match the socket's. Run
  `stat -c %g /var/run/docker.sock`, then `DOCKER_GID=<that number> scripts/jenkins-up.sh`.
- **No space left on device**: `docker system df`, then `docker builder prune -af` and `docker image prune -af`; `scripts/jenkins-up.sh --wipe`
  frees the build history.
- **Port 8081 busy**: `JENKINS_PORT=8082 scripts/jenkins-up.sh` (and forward that port).
- **Jenkins unhealthy at start**: `scripts/jenkins-up.sh --logs`; a JCasC error names the offending key in `jenkins/casc.yaml`.
- **Out of memory / a build killed**: `mem_limit` caps the agent (where the tests run) at 3 GB and the controller at 1.5 GB
  (`jenkins/docker-compose.yml`).
