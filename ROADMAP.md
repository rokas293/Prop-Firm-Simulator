# ROADMAP — Prop Eval Lab

## The goal

**Pass a Topstep $50K Combine and reach a payout, using a strategy that has beaten random entries on data it was never designed on.**
The platform that finds and proves that strategy — the **Prop Eval Lab** — is built as a production-grade DevOps project: tested, containerised, versioned, deployed and monitored.

Two tracks run side by side:

- **Track A — Strategy:** find an edge. TradingView is the fast idea screener; the Eval Lab is the judge.
- **Track B — Platform + DevOps:** every feature ships through a real pipeline. One tagged release per milestone.

The repo is public (code). The licensed data and the real app stay private; the public face is a showcase site running on the synthetic market.

---

## The finished product

One web app (this platform), four parts:

| Part | What it does |
|---|---|
| **1. Strategies** | Every idea (A1, A2, …): rules, stage in the funnel, why it died or survived. |
| **2. Import** | Drop a TradingView Strategy Tester export, or pick a strategy coded in the engine. |
| **3. Eval Lab** | "Would this pass a Topstep $50K?" Sweep risk per trade × reward:risk × DLL on/off → pass rate, days to pass, accounts per pass, **always next to random entries at the same sizing**. |
| **4. Replay** | Practise a strategy by hand on real bars (built). |

Two sites:

- **The app** — private, on the VM, real data. The tool I use.
- **The showcase** — public GitHub Pages site: what it is, screenshots and a demo on the synthetic market, the pipeline diagram, releases. For recruiters. No licensed data, ever.

---

## How TradingView Premium is used

| Feature | Use |
|---|---|
| Pine Script + Strategy Tester + Deep Backtesting | Screen an idea on full history in an evening |
| Export (list of trades / strategy report, XLSX/CSV) | Import into the Eval Lab (v0.3). Timestamps are in the chart timezone (no tz in the file) |
| Export chart data | Cross-check Databento bars (later) |
| Alerts with webhooks | Live signals into a paper-trading agent (later) |
| Bar Replay | Practise a strategy by hand once it survives testing |
| Community scripts / screeners | Idea source only — every idea still goes through the funnel |

Built-in features only (exports, webhooks); no scraping or unofficial APIs.

---

## Strategy funnel (Track A)

Every idea goes through the same stages. Log it in `EXPERIMENT_LOG.md` **before** testing it, including the ones that die. Variants (another target, range, window) are new ideas and are logged first too.

1. **Write it down:** rules, instrument, session, stop/target, why it might work.
2. **Pine screen (TradingView):** in-sample only (2021-07-16 → 2024-10-13), commission + slippage on, 1 contract.
   Kill if: < 200 trades, profit factor < 1.15 after costs, or one year carries it. Watch for repainting / `lookahead_on`.
3. **Eval Lab (v0.3+):** the strategy coded in the engine (or imported), Topstep rules, sweep risk × reward:risk.
   Kill if no setting beats random entries at the same sizing with a CI that excludes zero.
4. **Fresh-data test:** one run on data the idea never saw (after 2026-07).
5. **Paper trade ≥ 4 weeks:** live results within the backtest's range.
6. **Eval gate:** buy one Combine only if 3–5 pass. Monthly eval budget fixed in advance.

**Timebox:** 10 ideas through stage 2. If none survives, stop and reassess rather than keep tuning.

**Timebox progress: 5 of 10 ideas tested, 0 survivors.** Each was killed at stage 1 by its pre-registered rule (`EXPERIMENT_LOG.md`).

Ideas: ~~A1 NY opening-range breakout~~ (killed, PF 1.14) · ~~A2 overnight high/low sweep~~ (killed, PF 1.07; one year carries it) · ~~A3 trend-day pullback~~ (killed, PF 0.82, 118 trades) · ~~A4 VWAP stretch reversion~~ (killed, PF 0.85) · ~~A5 prior-day level break and retest~~ (killed, PF 0.85). Five more ideas to write down and test.

Closed: session-open strategy (R1/R2/E2 — negative expectancy; aggressive sizing passes ~24% but random entries pass ~22%; no edge). A1 to A5 (see `EXPERIMENT_LOG.md`).

---

## Releases (Track B)

Each release: features + the DevOps skill it forces, done criteria, then a GitHub Release with notes.
Only add a CV line once the release is done.

### Done
- **Phase 0 — Reset:** E2 closed, branches merged, docs archived, data moved to git-ignored `data/`, GitHub project board.
- **v0.1.0 — CI (2026-11-30):** GitHub Actions (lint, tsc, tests without licensed data, build, data-leak guard), uv lock, ruff/eslint baselines, branch protection proven with a deliberately broken PR.
- **v0.2.0 — Containers, Jenkins as code, demo mode (2026-12-09):** multi-stage non-root images (backend 838 → 568 MB, 600 MB budget), compose, `/api/health`, synthetic market running 242 data-dependent tests in CI, Jenkins as code (JCasC, declarative Jenkinsfile, shared library, controller/agent split), devcontainer, demo mode.
- **v0.3.0 — Eval Lab (2026-12-18):** TradingView trade-list import with fills inside the bar, any strategy against random entries at the same sizing, the Eval Lab pages, volume-rolled data (version 2), Python type checking in CI.
- **Infra:** Oracle Always Free VM auto-retry workflow (`.github/workflows/oci-vm-retry.yml`), running every 10 minutes until capacity frees up.

### v0.3 — Eval Lab
- [x] **TradingView import:** parse a Strategy Tester export (XLSX/CSV) with an explicit chart timezone; the import reports our totals next to TradingView's and refuses a list that does not match. (Points and trade-by-trade reconciliation, not TradingView's full performance summary. Known gap: our time exits come out about 1.1% better on A1, #62.)
- [x] **A1 in the engine:** the opening-range breakout as a native strategy, so reward:risk can be swept on real bars with Topstep rules.
- [x] **Eval Lab engine:** generalise the Pass Lab to any strategy (native or imported) × size × DLL on/off; random-entry baseline at the same sizing; pass rate, days to pass, accounts per pass, CI. (Risk per trade and reward:risk are swept for native strategies; an imported list has no stop, so it sweeps contracts, daily trade limit and profit stop.)
- [x] **Eval Lab UI:** strategy picker, sweep heatmap, strategy vs random, the "accounts until a pass" curve; Strategies page with funnel status; Import page.
- [x] Python type checking in CI, baselined like ruff (mypy; `scripts/mypy_baseline.py`, issue #23).
- **Done (v0.3.0):** an export or a native port gets a verdict against random entries. A new strategy still needs one parity check from a terminal before the app can run it, and the Eval Lab runs from a local checkout, not from the Docker images.
- **Moved:** SonarQube quality gate and the Eval Lab in the images to v0.4; the by-year report (#10), the import's time-exit gap (#62) and a parity check from the app to Later.
- **Skill:** background jobs.

### v0.4 — Deploy + monitoring (when the VM exists)
- [ ] Jenkins on the Oracle VM: the same `jenkins/` setup, wiped and rebuilt from JCasC there; settle the agent's Docker-socket question for a networked machine.
- [ ] Deploy: push → Jenkins builds, tests, tags images and deploys the app to the VM, reachable only by me (Tailscale or SSH tunnel).
- [ ] Image registry + versioned tags (GHCR; Artifactory as the enterprise equivalent).
- [ ] Monitoring: Prometheus + Grafana (uptime, request latency, job errors) and an alert when something is down.
- [ ] Security scanning in the pipeline: gitleaks, Trivy, pip-audit.
- [ ] SonarQube quality gate (from v0.3).
- [ ] The Eval Lab in the backend image: install the `research` extra (numba, psutil) within the size budget (from v0.3).
- **Done when:** a merge to main is live on the VM without manual steps, and a stopped container raises an alert.
- **Skill:** deployment, registries, monitoring, alerting, security scanning.

### v0.5 — Showcase site
- [ ] Public GitHub Pages site: what the project is, architecture and pipeline diagram, releases, screenshots/demo on the synthetic market.
- [ ] Built and deployed automatically by CI on every release.
- **Done when:** one URL explains the whole project to a recruiter.
- **Skill:** static site pipeline, Pages deploy.

### Next: perfect the current workspace, then the TradingView-style upgrade
1. **Polish first:** audit the existing replay/chart workspace and Eval Lab for bugs, rough edges and inconsistencies; fix them before adding features.
2. **Then the TradingView-style upgrade** (parked until 1 is done), in this order:
   - Multi-chart layouts: 1–4 synced panes, each with its own symbol and timeframe, crosshair/time sync, saved layouts.
   - Replay like TradingView: replay all charts in sync or a single chart, start from a bar / a date / the first date / a **random bar**, step and speed controls, replay timeframe, resume the last replay.
   - Blind study mode (for testing discretionary trading): random hidden dates, setup tags and A/B/C grades decided before playback, trades sent to the Eval Lab vs random entries.
   - Indicators: session boxes, overnight and prior-day levels, VWAP + bands, EMAs, opening range, with a settings panel (computed on the backend).
   - Drawing tools: fuller set (lines, channels, Fibonacci, …) and a floating style toolbar.
   - Theme: the soft pastel chart canvas look.
   - Reference screenshots (private, git-ignored): `reports/design-reference/`. Still wanted: indicators dialog + one indicator's settings, the layout grid menu, a selected drawing's style toolbar, chart settings → Appearance.

### Later
Gap by year in the Eval Lab (#10) · the import's time-exit gap (#62) · parity check started from the app · pyarrow exit race outside the image smoke test (#65) · pandas-stubs (#66) · Dependency upgrade (pandas 3 / numpy 2.4) proven by CI · scheduled data updates with validation · paper trading from TradingView webhooks · real Combine tracking and payouts · Terraform for the VM · more instruments.

---

## Running both tracks at once
- **Track B runs in Claude Code** (VS Code): give it the next release task; it plans, builds and runs the gate.
- **Track A runs in TradingView alongside:** Claude writes the Pine script from an idea's rules; I run it, log the result, and paste it for review.
- Memory: close TradingView/Chrome while Claude Code runs the full test gate or a long job.
- Review loop: paste Claude Code's plans and reports to the reviewer chat before approving or merging.
- End of each release: tag, release notes, one CV line, update this file.

## Guardrails
- Never commit market data or TradingView exports. Fixtures = derived or synthetic only.
- No eval purchases before the funnel's gate. Fixed monthly eval budget.
- Every pass rate is shown next to random entries at the same sizing; aggressive sizing alone passes ~22%.
- RAM: heavy services (Jenkins, SonarQube, monitoring) live on the VM, not the laptop.
