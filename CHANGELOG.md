# Changelog

All notable changes, one section per release (see `ROADMAP.md`). Dates are the day the tag was cut.

## [Unreleased]

## [0.3.0] - 2026-12-18 - Eval Lab

A strategy, coded in the engine or imported from TradingView, is judged on the Topstep $50K Combine against random
entries at the same sizing, on volume-rolled data, in pages built for it.

### Added
- **Eval Lab UI, page 1: the Eval Lab page** (issue #39): a terminal-style shell (dark icon rail, status strip, ticket
  panel around a themed canvas) for the lab pages only, with a scoped green accent (`DESIGN_LANGUAGE.md` section 11).
  The page shows the strategy/instrument/data-version picker, the in-sample tag and funnel badge, summary cards (pass
  rate, random pass rate, gap with 95% CI, days to pass), a risk × target gap heatmap (CI on hover, click or arrow keys
  to select), the eval ticket (pills, seeds, horizon, preview of configs and cache status, one Run button with live
  progress and Cancel), the accounts-until-a-pass and days-to-pass charts, and a passed and a failed sample attempt
  against the loss floor (end-of-day granularity). The best-of-N caveat is pinned. New API: `POST /api/eval-lab/jobs/preview`,
  `GET .../configs/{id}/sample/{passed|failed}` (re-runs the stored sample start through the real engine,
  `propbt/eval_lab/sample.py`, outside the simulator hash) and `GET /api/eval-lab/ideas` (`propbt/config/ideas.yaml`
  joined with the newest result). Results now carry `current`: false when the simulator code has changed since the job
  ran.
  Results open with a plain verdict ("No edge detected" / "Edge detected"), strategies and configs are named in words,
  and the best-of-N caveat is one line with the full text behind it.
- **Eval Lab UI, page 2: Strategies** (issue #39): every idea with its funnel stage, rules and kill reason, its latest
  result per market (verdict, best config in words, pass rate next to random entries, gap with CI, best-of-N caveat) and
  "Open in Eval Lab" on that strategy and market. The session-open idea shows E2's own figures from the Pass Lab
  results file (data v1), and experiment codes are small tags beside the names. `GET /api/eval-lab/ideas` results now carry the whole best config, the
  verdict and the caveat.
- **Eval Lab UI, page 3: Import** (issue #39): drop a TradingView XLSX or CSV export, set the chart timezone, symbol, data version,
  bar length and fill mode, and read the reconciliation: matched share, unmatched trades with their reasons, and our
  totals next to TradingView's, with the known optimism gap stated. Refusals are shown in words with their numbers.
  Stored imports are listed with "Open in Eval Lab" and can be deleted after a confirmation; a delete keeps the
  register of configs already tried. Uploading the same file with the same settings returns the stored import; with
  other settings it makes a new import, and imports that share a file name are labelled with their settings (the CLI
  import is unchanged). New API: `DELETE /api/eval-lab/imports/{id}`; unreadable files and unknown
  timezones are refused (422) instead of failing.
- **Python type checking in CI** (issue #23): mypy as a step of the Python job and a stage of the Jenkinsfile, run by
  `scripts/mypy_baseline.py` against `mypy-baseline.txt`. The baseline is the errors that existed when the gate was
  added (447: 258 in `propbt/eval_lab`, which is checked strictly, 189 in 51 other files), keyed on file, error code
  and message, so any NEW error fails, in a baselined file too; shrink it by fixing errors and running the script with
  `--update`. mypy rather than pyright because it is a plain Python dependency in `uv.lock` (five new packages, nothing
  else moved) and has per-module settings. Untyped libraries (pandas, pyarrow, numba, ...) are `Any`; `pandas-stubs` is
  a follow-up.
- **Eval Lab: trade-list import with fills inside the bar** (`--fill-mode level`, or `auto`, which reads the prices).
  A stop entry, stop or target exported from TradingView is placed on the first of our 1-minute bars that reaches its
  level, after a per-day price offset measured from the export; a level that is never reached is listed as unmatched,
  never guessed. The bar-open/close mode is unchanged, and which mode ran is reported. The simulator gains a
  per-signal target (`tp_points`, no change for a native strategy), so simulator and record hashes change.
  A trade that cannot be placed is **kept, not dropped**: flagged "unmatched (TV prices)" and credited at
  TradingView's exported prices (less our slippage and commission) as a realised amount, a loser's whole loss on its
  entry bar and a winner's profit on its exit bar, with no path in between (a winner's drawdown before its exit is not
  modelled). The report gives totals both ways (all trades, matched only) and the unmatched share of trades and of
  absolute P&L; an import is refused when more than 5% of its trades, or 10% of its absolute P&L, are unmatched. The
  engine gains an off-by-default `cash_events` input (`EngineStepper`, `run_backtest`, `run_combine_attempt`) and the
  simulator the same credit, checked against each other by the parity gate. Fixes a recorder whose `tp_points`
  column came out empty (A1).
- **Eval Lab engine** (#38, `python -m propbt.eval_lab`): any registered strategy (session-open, A1, an imported
  TradingView list) against random entries at the same sizing, on data version 1 or 2, in-sample only. A parity gate
  against the real engine, background jobs that resume and fit the free memory, and a per-strategy register that the
  best-of-N caveat counts. API under `/api/eval-lab`.
- **"Close at market" order** (`OrderType.CLOSE`): closes the open position at the close of the next bar, after that
  bar's stop, target and prop rules. Only an imported trade list uses it; no existing result moves.
- **A1, the New York opening-range breakout, as a native strategy** (`python run.py a1`, in-sample only): range, window,
  reward:risk, size (contracts or $ risk) and flat time are config. Killed at the Pine screen; ported for the Eval Lab.
- **Stop-entry orders** the engine can run a breakout with: one-cancels-other groups, expiry, and absolute SL/TP levels.
- A trade-by-trade comparison with a TradingView export (`propbt/research/a1_tv_compare.py`), reading XLSX or CSV.
- `scripts/fetch_contracts.py`: per-contract MNQ/MES bars from Databento, cost shown first (new `fetch` extra).
- **Data versions** (#47): results, sessions and runs record which data they were made on, and a volume-rolled version 2
  can sit next to the original files. With version 2, nothing is held across a contract switch ("closed for roll").
  Its in-sample results on version 1 do not change.
  (A run that covers an excluded day, below, no longer opens a position on it, on either version.)
- **Data-day flags** (#47): degraded dates are flagged in replay, and a trading day with an hour or more of data
  missing (2025-11-28 only) takes no new position in research runs.
- A1 and the R2 research re-run in-sample on data version 2, next to version 1
  (`docs/experiments/data_v2_rerun.md`).
- `scripts/fetch_dataset_condition.py`: the days Databento marks as degraded.
- `python -m propbt.data.build_v2`: builds version 2 from the contract files and checks it; the committed roll calendar
  and the check report (`docs/data/DATA_V2_CHECK.md`).

### Fixed
- **The backend image's smoke test no longer aborts intermittently** (issue #35). It read its parquet round trip with
  pyarrow's thread pool, and a process that exits straight after such a read aborts at interpreter shutdown
  ("terminate called without an active exception", exit 134): reproduced on GitHub runners at roughly 1 run in 8, with
  and without the Flight libraries (so the `rm` of #26 is not the cause) and on Debian 12 and 13. The read is now
  `use_threads=False`. Only the build-time check was changed; the app's own parquet reads are not.

### Changed
- **Data version 2 is the default for new work** (`default_version: 2` in `propbt/config/data.yaml`): new sessions and
  new `run.py` runs use the volume-rolled bars, where the manifest exists (otherwise version 1). A stored session or run
  keeps its own `data_version`, and its bars. The session header, the run viewer and the runs list show which one.
  Pass Lab (E2) stays on version 1.
- A stop **entry** that the bar gaps through now fills at the open instead of the trigger. No earlier strategy used stop
  entries, so no recorded result moves.
- The data-leak guards (repo and image) now refuse `.xlsx` and `.dbn.zst` as well.
- **ZN is not available in the app** for now: the file holds each contract past the point where trading leaves it (#47).

### Not in this release
- The cloud VM, deploy, image registry, monitoring and security scanning (v0.4).
- SonarQube quality gate, and the Eval Lab in the Docker images (moved to v0.4).
- Gap by year in the Eval Lab pages (#10), and a parity check started from the app.

### Known limits
- **In-sample only.** The Eval Lab has no out-of-sample option, so nothing it shows is evidence of an edge.
- **The Docker images cannot run the Eval Lab** (no numba or psutil in them): it runs from a local checkout.
- A new strategy or import needs one parity check from a terminal before the app can run it.
- Imported level fills came out about 1.1% better than TradingView on A1, all of it in time exits (#62).
- Each settings variant of an imported file keeps its own count of configs tried.

## [0.2.0] - 2026-12-09 - Containers, Jenkins as code, demo mode

The platform now runs from two small images, tests the important `needs_data` checks in CI without licensed data,
rebuilds its own Jenkins from the repo, and starts on generated data with one command. Not deployed anywhere yet.

### Added
- **Synthetic market** (`propbt/data/synthetic.py`): a seeded, byte-reproducible generator of 1-minute MNQ/MES/ZN bars and a
  news calendar in the exact schema of the licensed files (CME hours, the daily halt, weekends, both DST changes, a
  closure and outages, session-varying volatility, compression/breaks, news shocks, a trend day, a V-reversal, a weekend
  gap). Integer draws only, so the same seed gives the same bits on any platform. Nothing licensed, nothing fitted.
- **`needs_data` tests in CI**: every one of the 292 is classified in `tests/synthetic/classification.json`. 234 pass
  unchanged on the synthetic market and now run in CI (`-p tests.synthetic.plugin --synthetic-market`), 8 have ports
  under `tests/synthetic/` and `app/backend/tests/synthetic/`, 50 stay real-data-only (the 41 licensed goldens, the
  Pass Lab calendar/parity checks that read the git-ignored E2 cache).
- **Vacuity audit** (`tests/synthetic/audit.py`, verdicts in `classification.json`): of the 234 class (a) tests, 105 were
  flagged (assertion shapes that can pass on empty results, or no engine entries), 100 confirmed by what they exercised,
  5 got a port that asserts the missing premise (`app/backend/tests/synthetic/test_vacuity_ports_synth.py`).
- **CI job "Synthetic market tests"**: the class (a) runs, in parallel with the python job (own 25-minute timeout).
- **Synthetic golden set** (`tests/fixtures/synthetic_golden/`, results only; the leak guard still refuses bars) and a
  test that reproduces it exactly; the licensed goldens are untouched.
- **Docker images and compose** (`docker/`, `docker-compose.yml`): backend (FastAPI + engine, locked `viz`
  dependencies) and frontend (nginx). Market data is never in an image; it is mounted read-only. Non-root, all
  capabilities dropped. See "Run with Docker" in the README.
- **Demo mode** (`docker compose up --build frontend-demo`): a compose `demo` profile whose one-shot init service writes the
  synthetic market into a named volume that the backend mounts read-only. `/api/health` reports `demo: true` when the data
  directory holds the generator's marker file (`.synthetic_market.json`, not config); the UI shows a "Synthetic demo
  data" badge and only renders that flag. The Containers job runs the profile (health, bars, read-only volume); the
  layer scan still passes because the data lives in a volume. See "Run the demo" in the README.
- **`GET /api/health`** now returns `version`, `git_sha` and data presence flags (existence checks only).
- **CI job "Containers (build, compose, layer scan)"**: builds both images, starts the stack with no market
  data, smoke-tests it, and scans every image layer (`scripts/check_image_no_data.py`).
- **Jenkins as code** (#28; `jenkins/`, `Jenkinsfile`, `vars/pythonTests.groovy`, `.devcontainer/`,
  `scripts/jenkins-up.sh`): a Jenkins image (JDK 21 LTS, pinned plugins, uv, Python 3.11, Node 22, Docker CLI; amd64 and
  arm64) configured entirely by JCasC (admin from environment secrets, the shared library, a polling pipeline job). The
  Jenkinsfile mirrors the CI: ruff, three parallel test groups (no market data / synthetic market / frontend), image
  build, data-leak guard and layer scan, image size budget, JUnit and artifacts, Docker cleanup. `jenkins/README.md` has
  the click-by-click Codespace runbook. In a Codespace, build #1 succeeded (2026-12-02); the wipe-and-rebuild check has
  not been done there yet, only in the CI Jenkins job. Not yet run on an ARM machine.
- **CI job "Jenkins (image, JCasC boot, full build)"** (not a required check): builds the image, checks the job and library
  came from JCasC, validates the Jenkinsfile, wipes JENKINS_HOME and boots again, then runs one full build.
- **Backend image size budget** (#29): the Containers job and the Jenkinsfile fail if the backend image is over 600 MB as
  `docker image ls` prints it, and print the size (`scripts/check_image_size.sh`). The budget was set after seeing the
  slimming result.

### Changed
- **Version 0.2.0** (`pyproject.toml`, `uv.lock`; the image's `/api/health` reports it).
- **Slimmer backend image** (#29): 838 MB to 568 MB (`docker image ls`), cold `import app.backend.main` 0.93 s to 0.97 s
  (median of 7 containers, both measured on one runner). The build prunes tests, type stubs, headers and C sources from
  site-packages and keeps the precompiled bytecode.
- **matplotlib is now the optional `plots` extra** (#29), also listed in `dev`. Only `run.py evaluate` needs it, and it
  says how to install it if missing. It is no longer in the backend image.
- **No Arrow Flight in the backend image** (#29): pyarrow's Flight libraries are removed, so `import pyarrow.flight` fails
  inside the container.
- **Jenkins builds off the controller**: the controller has 0 executors and holds only Jenkins and its plugins; one
  permanent inbound agent (`jenkins/agent.Dockerfile`, label `propbt`, WebSocket) has the toolchain, the workspace and
  the Docker socket. The agent's secret is derived by the controller and passed through a private volume. The CI Jenkins
  job now starts Jenkins with `scripts/jenkins-up.sh` and checks the executors, the agent, the wipe and that the build ran
  on the agent. An existing install should be wiped once (`jenkins/README.md`). Not yet run in a Codespace.

### Not in this release (moved to v0.3 "Deploy + TradingView bridge")
- Jenkins on a cloud VM, and the deploy (reachable only by me): the VM is not set up. Issues #6, #7.
- Python type checking in CI (#23) and the pandas 3 / numpy 2.4 upgrade (#20): both still open.

### Known limits
- Not running anywhere but a developer machine, Codespace and CI. No image registry, TLS or multi-arch app images.
- The Jenkins agent mounts the host's Docker socket, so anyone who can run a build can control the host's Docker. It is a
  convenience for builds on a private machine, not a security boundary.
- The wipe-and-rebuild of the agent setup is proven in CI's Jenkins job, not in a Codespace or on an ARM machine.
- The demo's prices are generated. They have the files' shape and the rules' structure, not a market's behaviour.

## [0.1.0] - 2026-11-30 - CI

Every change to `main` now goes through a pull request that CI has to pass, with no market data on the runner.

### Added
- **GitHub Actions CI** (`.github/workflows/ci.yml`, on pull requests and pushes to `main`; `contents: read`;
  `timeout-minutes` on every job; superseded runs are cancelled on pull requests only):
  - **python**: `uv sync --frozen`, `ruff check .`, then the engine suite and the backend suite with
    `-m "not needs_data"` against an empty `PROPBT_DATA_DIR`. JUnit XML is uploaded as an artifact.
  - **frontend**: `npm ci`, ESLint, vitest, `tsc` + production build (Node from `.nvmrc`).
  - **data-guard**: `scripts/check_no_market_data.py`.
- **Branch protection on `main`** (ruleset, no bypass for anyone): pull request required, the three checks
  required and up to date, force-pushes and deletion blocked. Proven by PR #22 (a deliberately broken test).
- **Lock file**: `uv.lock` for Windows and Linux, `.python-version` 3.11. The numeric stack is held at the
  versions the golden results were produced with (numpy 2.1, pandas 2.2, pyarrow 23, numba 0.65); lifting that
  is issue #20.
- **ruff** config + baseline (default rules; 1,847 existing violations in 118 files baselined per file).
- **ESLint 9** flat config + baseline (0 errors, 17 warnings), `.nvmrc` 22.
- **Data-leak guard** with tests and an optional pre-push hook (`git config core.hooksPath scripts/hooks`).
- **`needs_data` policy**: tests that need the licensed data carry the marker; CI deselects them. On a machine
  with an empty data dir they now fail with a "needs data: ..." message naming the folder. `PROPBT_ALLOW_SKIPS`
  is never set in CI.
- CI status badge in the README.

### Fixed
- `propbt/sim/monte_carlo.py`: numpy is imported at module level, so the annotations of
  `_max_drawdown_rows` resolve (`typing.get_type_hints` used to raise `NameError`).

### Before this release (Phase 0)
- E2 Pass Lab closed with no in-sample edge over random entries; E1 dropped (`EXPERIMENT_LOG.md`).
- Market data moved to the git-ignored `data/` folder, set with `PROPBT_DATA_DIR`; old spec files moved to `docs/archive/`.

### Known
- 118 files are baselined for ruff and the frontend has 17 ESLint warnings: clean-up is opt-in, per file.
- `propbt/research/pass_lab/run_parity.py` has closures over loop variables (ruff B023, baselined).
- Python type checking is not in CI yet.

[0.1.0]: https://github.com/rokas293/Prop-Firm-Simulator/releases/tag/v0.1.0
