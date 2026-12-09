# ROADMAP — Prop Firm Simulator

## The goal

**Pass a Topstep $50K Combine and reach a payout, using a strategy that has beaten random entries on data it was never designed on.**
The platform that finds and proves that strategy is built as a production-grade DevOps project: tested, containerised, versioned, deployed and monitored.

Two tracks run in parallel and meet at the end:

- **Track A — Strategy:** find an edge. TradingView is the fast idea screener; this platform is the judge.
- **Track B — Platform + DevOps:** every feature ships through a real pipeline. One tagged release per milestone.

Private use only: the repo is public (code), the data and the running app are not.

---

## How TradingView Premium is used

| Feature | Use |
|---|---|
| Pine Script + Strategy Tester | Prototype an idea in an evening |
| Deep Backtesting | Test on full history, not just loaded bars |
| Strategy Tester → export List of Trades | Import into this platform (v0.3) to judge it against Topstep rules + random entries |
| Export chart data | Cross-check Databento bars (v0.5 data validation) |
| Alerts with webhooks | Send live signals from Pine strategies into the platform's paper-trading agent (v0.6) |
| Bar Replay | Practise a strategy by hand once it survives testing |
| Community scripts / screeners | Idea source only — every idea still goes through the funnel |

Use built-in features only (exports, webhooks); no scraping or unofficial APIs — they break without warning.

---

## Strategy funnel (Track A)

Every idea goes through the same stages. Log every idea in `EXPERIMENT_LOG.md` **before** testing it, including the ones that die.

1. **Write it down:** rules, instrument, session, stop/target, why it might work.
2. **Pine screen (TradingView):** in-sample dates only (2021-07 → 2024-10), commission + slippage on.
   Kill if: < 200 trades, profit factor < 1.15 after costs, or only one year carries it. Watch for repainting / `lookahead_on`.
3. **Platform judge (v0.3+):** import the trade list, re-simulate on Databento bars under Topstep rules, compare pass rate with random entries at the same sizing.
   Kill if the gap's CI includes zero.
4. **Fresh-data test:** one run on data after 2026-07 (didn't exist when the idea was designed).
5. **Paper trade ≥ 4 weeks** (v0.6): live results within the backtest's range.
6. **Eval gate:** buy one Combine only if 3–5 pass. Monthly eval budget fixed in advance.

Starting idea list (to fill in week 1): NY opening-range breakout · VWAP mean reversion · overnight high/low sweep · trend-day continuation · prior-day level reaction.

Closed: session-open strategy (R1/R2/E2 — negative expectancy; aggressive sizing passes ~24% but random entries pass ~22%; no edge).

---

## Releases (Track B)

Each release: features + the DevOps skill it forces, done criteria, then a GitHub Release with notes.
Only add a CV line once the release is done.

### Phase 0 — Reset (week 0)
- [x] Push the last E2 commit; close E2 in `EXPERIMENT_LOG.md`; drop E1.
- [x] Merge `e2-pass-lab` and `ci/phase1` into `main` (after the push safety check).
- [x] Move root spec/roadmap files into `docs/archive/` (kept at root: README, CLAUDE.md, ROADMAP.md, THIRD_PARTY_NOTICES.md, plus the live EXPERIMENT_LOG.md and DESIGN_LANGUAGE.md).
- [x] Move parquets and `news_events.csv` into git-ignored `data/` with a `PROPBT_DATA_DIR` setting.
- [x] GitHub Project board with one milestone per release (milestones v0.1–v0.7, issues #1–#19, project: https://github.com/users/rokas293/projects/3).

### v0.1 — CI (weeks 1–2)
- [x] `needs_data` marker (done on `ci/phase1`), Python lock file, ruff + eslint baselines.
- [x] GitHub Actions: lint, frontend type check (`tsc`), `pytest -m "not needs_data"`, vitest, frontend build, data-leak guard. (Python type checking is not in CI yet: first item of v0.2.)
- [x] Branch protection; status badge.
- **Done when:** a broken test blocks a PR; no market data anywhere in CI. **Done, v0.1.0 (2026-11-30):** PR #22 broke one engine test on purpose, CI went red and GitHub refused the merge.
- **Skill:** CI, test strategy under licensed-data constraints.

### v0.2 — Containers, Jenkins as code, demo mode (weeks 3–5)
- [x] Multi-stage Dockerfiles, `.dockerignore`, Compose, `/api/health` with version + data status, data mounted read-only.
- [x] Synthetic market fixture: runs golden/causality/parity tests in CI (`propbt/data/synthetic.py`, `tests/synthetic/`).
- [x] Synthetic market as a demo mode (the app on generated data, no licensed files): `docker compose up --build frontend-demo`, `demo: true` in `/api/health`, a badge in the UI, run in CI.
- [x] Jenkins as code, in the repo: declarative Jenkinsfile, shared-library step, JCasC, builds on a separate inbound agent (`jenkins/`, `.devcontainer/`). Proven in the CI Jenkins job (boot from JCasC, wipe and boot again, one full build on the agent); build #1 was green in a Codespace on the earlier single-container setup.
- **Done (v0.2.0):** images, compose, health, a synthetic market in CI, Jenkins that comes back from JCasC alone (in CI's Jenkins job, not yet on a VM), demo mode. **Moved to v0.3:** the cloud VM, deploy, Python type checking.
- **Skill:** Docker, Jenkins/Groovy, JCasC.

### v0.3 — Deploy + TradingView bridge (weeks 6–8)
Moved from v0.2:
- [ ] Jenkins on a cloud VM (the Oracle ARM VM, pending): the same `jenkins/` setup, wiped and rebuilt from JCasC there, and the agent socket question (the agent has the Docker socket; see `jenkins/README.md`) settled for a machine that is on a network.
- [ ] Deploy to the VM, reachable only by me (e.g. Tailscale); push → Jenkins builds, tests, tags and deploys.
- [ ] Python type checking in CI (mypy or pyright), baselined like ruff.
- [ ] Dependency upgrade (pandas 3 / numpy 2.4) proven by CI.

TradingView bridge:
- [ ] Import a Strategy Tester trade list (CSV/XLSX).
- [ ] Re-simulate those trades on Databento bars under Topstep rules; flag differences from TradingView's P&L (fill optimism).
- [ ] One-click report: pass rate vs random entries, by year, by sizing.
- **Done when:** a Pine strategy goes from TradingView export to a Pass Lab verdict in minutes.
- **Skill:** SonarQube quality gate, image registry + versioned tags (Artifactory as the enterprise equivalent).

### v0.4 — Research lab (weeks 9–11)
- [ ] Idea registry in the app: every idea, its stage in the funnel, kill reason.
- [ ] Experiments run as background jobs with progress and resume.
- **Skill:** job queue, workers, resource limits.

### v0.5 — Data pipeline (weeks 12–13)
- [ ] Scheduled Databento update + validation (gaps, rolls, cross-check against a TradingView export).
- [ ] Alerts when the job fails.
- **Done when:** fresh data arrives without manual steps; a bad file is rejected.
- **Skill:** scheduled pipelines, data validation, alerting. Check Databento pricing first.

### v0.6 — Paper trading + monitoring (weeks 14–17)
- [ ] Webhook endpoint receives TradingView alerts; the agent paper-trades them under Topstep rules.
- [ ] Live journal; daily report.
- [ ] Prometheus + Grafana: uptime, webhook latency, agent errors.
- **Skill:** live services, secrets, monitoring, security scanning (gitleaks, Trivy, pip-audit).
- Real-time CME data on TradingView is a paid add-on — needed here.

### v0.7 — Eval mode
- [ ] Track a real Combine: rules, consistency, best day, distance to MLL, live vs backtest.
- [ ] Payout tracking for the funded account (its own rules, e.g. 40% consistency).
- Check Topstep's rules on automation before automating any execution; default is signals + manual execution.

### Later
AI journal/coach agent · Terraform for the VM · more instruments.

---

## Running both tracks at once
- **Track B runs in Claude Code** (VS Code): give it the next release task; it plans, builds and runs the gate.
- **Track A runs in TradingView while that happens:** write or screen the next Pine idea (Claude writes the Pine script from the idea's rules; you run it in the Strategy Tester and log the result).
- Memory: close TradingView/Chrome while Claude Code runs the full test gate or a long job.
- Review loop: paste Claude Code's plans and reports to the reviewer chat before approving or committing.
- End of each release: tag, release notes, one CV line, update this file.

## Guardrails
- Never commit market data or exports. Fixtures = derived or synthetic only.
- No eval purchases before the funnel's gate. Fixed monthly eval budget.
- Interview first: v0.1–v0.2 are the top Track B priority.
- RAM: heavy services (Jenkins, SonarQube, monitoring) live on the VM, not the laptop.
