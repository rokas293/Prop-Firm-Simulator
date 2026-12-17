# CLAUDE.md — FX Replay-style manual backtesting/replay platform (MNQ/MES)

An FX Replay-style manual backtesting/replay/journaling platform for MNQ/MES (`docs/archive/FXR_SPEC.md`), built on top of the `propbt` automated backtest engine that validates a strategy against the Topstep $50k Combine (full framing: `docs/RESEARCH_METHODOLOGY.md`). This file is the lean contract — detail lives in `docs/` and the top-level spec files; read those on demand, not every turn.

## Commands
- Environment: always `uv sync --frozen --extra dev --extra viz --extra research --extra fetch` (all four extras, into `.venv`; never system Python). A sync with fewer extras silently uninstalls the others (e.g. `databento`, `numba`), so tests and the data tools then fail in confusing ways
- Dev (both servers): `npm run dev`
- Frontend typecheck + build: `npm --prefix app/frontend run build`
- Frontend tests: `npm --prefix app/frontend test`
- Backend (viz API) tests: `python -m pytest app/backend/tests`
- Engine (propbt) tests: `python -m pytest`
- Lint: `ruff check .` (Python, baselined) and `npm --prefix app/frontend run lint` (ESLint, needs Node 22 per `.nvmrc`)
- Type check: `python scripts/mypy_baseline.py` (mypy; new errors fail, `propbt/eval_lab` is strict, old errors are in `mypy-baseline.txt`)
- Data-leak guard: `python scripts/check_no_market_data.py` (also CI; optional pre-push hook: `git config core.hooksPath scripts/hooks`)
- Jenkins as code (Codespace or any Docker host; runbook `jenkins/README.md`): `scripts/jenkins-up.sh` (`--wipe`, `--down`, `--logs`); keep `Jenkinsfile` in step with `ci.yml` (guard: `tests/test_jenkins_as_code.py`); regenerate plugin pins with `python scripts/jenkins_plugin_lock.py`
- Containers: `docker compose up --build` (http://localhost:8080; data mounted read-only via `PROPBT_HOST_DATA_DIR`, never baked in); image layer scan: `python scripts/check_image_no_data.py IMAGE.tar` (CI job "Containers")
- CI test commands (no market data; `needs_data` tests deselected): `python -m pytest -m "not needs_data"` and `python -m pytest app/backend/tests -m "not needs_data"`
- Synthetic market (`propbt/data/synthetic.py`, deterministic, no licensed data): the original `needs_data` tests that pass unchanged on it run in CI via `python -m pytest -p tests.synthetic.plugin --synthetic-market -m needs_data` (add `app/backend/tests` for the backend); ports and the synthetic golden set are ordinary tests under `tests/synthetic/` and `app/backend/tests/synthetic/`; write a data dir with `python -m propbt.data.synthetic --out DIR`. See `tests/synthetic/README.md`

## Non-negotiable invariants
- **No look-ahead, ever.** Two distinct conventions, don't conflate: `propbt` decides on bar `t`, executes at `t+1` (`docs/DATA_AND_RULES.md`); the FXR sim broker fills at the cursor bar's own close/intrabar cross (`docs/archive/FXR_SPEC.md` §3).
- **Engine-truth.** The frontend renders; it never recomputes trades, PnL, or prop-rule state — `propbt` and the sim broker are the sole sources of truth (`app/README.md`, `docs/archive/VIZ_SPEC.md`).
- **KLineCharts is the price engine** (`app/frontend/src/chart/kl/`). **lightweight-charts is only `RiskChart.tsx`** (Prop Risk panel) — never reintroduce it for price/candles.
- **Every phase ends green via the `verifier` subagent** — don't dump raw tsc/vitest/pytest/build output into the main session.
- **UI obeys `DESIGN_LANGUAGE.md`** — check new surfaces with the `design-auditor` subagent.

## Where things live
- Data, instruments, Topstep rules: `docs/DATA_AND_RULES.md`
- Strategy under test: `docs/STRATEGY.md`
- Engine architecture + conventions: `docs/ARCHITECTURE.md`
- Research methodology (the metric, anti-overfitting): `docs/RESEARCH_METHODOLOGY.md`
- Viz/replay data contract: `docs/archive/VIZ_SPEC.md` · manual-replay platform: `docs/archive/FXR_SPEC.md` · visual bar: `DESIGN_LANGUAGE.md`
- Phased build plans: `docs/archive/BUILD_PROMPTS.md`, `docs/archive/BUILD_PROMPTS_VIZ.md`, `docs/archive/FXR_BUILD_PROMPTS.md`
- Code: engine `propbt/`, backend API `app/backend/`, frontend `app/frontend/src/`
