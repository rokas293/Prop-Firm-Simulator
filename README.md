# FXR manual backtesting platform (MNQ / MES)

[![CI](https://github.com/rokas293/Prop-Firm-Simulator/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/rokas293/Prop-Firm-Simulator/actions/workflows/ci.yml)

An FX Replay-style platform for manually backtesting, journaling and analyzing
trades on MNQ and MES futures, built on top of `propbt`, an automated backtest
engine that validates a strategy against the Topstep $50k Combine rules
(`CLAUDE.md`, `docs/archive/FXR_SPEC.md`).

## What it does

- **Replay sessions.** Pick MNQ or MES, a timeframe and a start time (or a
  random one) and step or play through history. Future bars are never shown or
  fillable.
- **Simulated broker.** Market buy/sell, Long/Short Position tools on the chart
  feeding a Place Order dialog (risk-based sizing, market/limit/stop, tags and a
  checklist), right-click limit/stop orders, partial closes, break-even and
  trailing, with commissions. Fills are deterministic from the bars up to the
  cursor.
- **Discipline tools.** Random start, an optional lock that stops the replay
  going back past a placed trade, and a bar magnifier that shows the 1-minute
  bars inside a revealed bar (never past the cursor).
- **Topstep Combine sim.** Optionally judge a session against the profit
  target, trailing max loss, daily loss limit, consistency rule and the
  5-contract cap.
- **Journal.** Every closed trade is logged with notes, tags, setup, grade and
  screenshots, and you can jump the chart back to any trade.
- **Analytics.** Stats, equity, drawdown and heat, breakdowns, trade-sequence
  Monte Carlo and the Combine verdict, per session or pooled per instrument.
- **Keyboard.** Shift+B / Shift+S / Shift+C trade, Space plays, `.` steps; press
  `?` in the app for the full list.

## Run the platform

```bash
uv sync --frozen --extra dev --extra viz --extra research   # once (see Setup below)
npm install                        # once, project root
npm --prefix app/frontend install  # once
npm run dev                        # backend :8000 + frontend :5173
```

Open **http://localhost:5173**, go to the **Sessions** tab and choose **New
session**. Sessions are stored in `bt_sessions/`; set `PROPBT_BT_SESSIONS_DIR`
to keep them elsewhere (handy for experiments). More in `app/README.md`.

## Market data (not included)

Market data is not part of this repository -- supply your own 1-minute bars
(for example from Databento) as parquet files in the git-ignored **`data/`** folder, with
the names in `propbt/config/data.yaml` (set `PROPBT_DATA_DIR` to keep them elsewhere):

- `MES_1m.parquet`
- `MNQ_1m.parquet`
- `ZN_1m.parquet` (only the automated-backtest side uses ZN)

Each file is indexed by `ts_event` (UTC) with `open`, `high`, `low`, `close`
and `volume` columns. The news-spike leg also reads an event calendar,
`news_events.csv` (columns `timestamp_utc,event,impact`), read from the same folder (file name set in
`propbt/config/strategy.yaml`). `*.parquet`, `*.csv` and `*.dbn` are
git-ignored so these files can't be committed by accident.

## Screenshots

_Placeholder: add screenshots here (sessions list, session workspace with the
trade ticket, journal, analytics)._

<!-- ![Session workspace](docs/img/workspace.png) -->

## The propbt engine

`propbt` is the automated backtest engine underneath. `python run.py review`
writes run bundles that the same app can review under the **Runs** tab.

## Setup

```bash
# Supported: uv, from the lock file (Windows and Linux; Python 3.11, see .python-version)
uv sync --frozen --extra dev --extra viz --extra research
```

`uv.lock` pins the versions the tests and the recorded results were produced with (numpy 2.1,
pandas 2.2, pyarrow 23, numba 0.65). A plain `pip install -e ".[dev,viz,research]"` still works,
but it resolves newer, **untested** versions (currently pandas 3 / numpy 2.4); use it only to try an
upgrade. Moving the lock to newer versions is a deliberate change: re-run the golden tests with the
data first (tracked in the "Dependency upgrade" issue).

Data files (`MES_1m.parquet`, `MNQ_1m.parquet`, `ZN_1m.parquet`) are expected
in `data/` (or `PROPBT_DATA_DIR`), per `propbt/config/data.yaml`.

## Run

```bash
python run.py inspect --symbol MES --date 2025-03-10
```

Prints that trading day's session anchors (Asia/London/NY, America/New_York
wall clock), fair value (close of the 1-min bar immediately before each
anchor), a scoped data-integrity summary, and any nearby *estimated* roll
date (see caveat below).

## Tests

```bash
pytest
```

Skipped tests fail the gate (see `conftest.py`). If you don't have the Databento
data files, set `PROPBT_ALLOW_SKIPS=1` to run the tests; skips then stay skips.

## CI

`.github/workflows/ci.yml` runs on every pull request and on pushes to `main`, with no market data:

- **python**: `ruff check .`, then `pytest -m "not needs_data"` for the engine and for `app/backend/tests` (JUnit XML is
  uploaded as an artifact). `PROPBT_ALLOW_SKIPS` is never set in CI.
- **synthetic** ("Synthetic market tests", in parallel): the `needs_data` tests that pass unchanged on the generated
  synthetic market (`-p tests.synthetic.plugin --synthetic-market -m needs_data`, engine then backend; see
  `tests/synthetic/README.md`).
- **frontend** (Node from `.nvmrc`): `npm ci`, `npm run lint` (ESLint; errors fail, the baseline warnings don't),
  `npm test`, `npm run build`. Linting needs Node 20.9+ locally.
- **data-guard**: `python scripts/check_no_market_data.py` fails if a `.parquet`/`.csv`/`.dbn` file is tracked
  outside `tests/fixtures/`, any tracked file is over 5 MB, or a tracked parquet has open/high/low/close/volume columns.

Optional, to run the same data check before every push (once per clone):

```bash
git config core.hooksPath scripts/hooks      # undo: git config --unset core.hooksPath
```

## Jenkins

`Jenkinsfile`, `vars/` (shared library), `jenkins/` (controller and agent images, JCasC, compose) and `.devcontainer/`
define a self-hosted Jenkins that mirrors the CI above: `scripts/jenkins-up.sh` builds and starts it (Codespace or any
Docker host). The controller has no executors; builds run on one inbound agent. A wiped Jenkins comes back from
`jenkins/` alone. GitHub Actions stays the merge gate. Start here:
[`jenkins/README.md`](jenkins/README.md).

## Run the demo

No market data needed. One command, then open http://localhost:8080:

```bash
docker compose up --build frontend-demo
```

A one-shot container generates the deterministic synthetic market (`propbt/data/synthetic.py`) into a named volume
(`demo_data`), the backend mounts it read-only, and the app shows a **Synthetic demo data** badge. The prices are
generated, not real: nothing you see or fit on them says anything about a real market. Same seed, same bytes, every
time. `docker compose down -v` removes the demo volumes. The demo and the real-data stack below share a port, so run
one at a time. The real-data setup is unchanged.

## Run with Docker

```bash
docker compose up --build          # http://localhost:8080 (bound to 127.0.0.1 only)
PROPBT_HOST_DATA_DIR=/path/to/data docker compose up   # mount your market data (default ./data)
```

- **Two images**: `docker/backend.Dockerfile` (FastAPI + the engine, Python 3.11, locked `viz` dependencies only)
  and `docker/frontend.Dockerfile` (Vite build served by nginx, which proxies `/api/` to the backend).
- **No market data in any image.** `.dockerignore` excludes it and the Dockerfiles `COPY` explicit paths only.
  `./data` (or `PROPBT_HOST_DATA_DIR`) is mounted at `/data` **read-only**. Without it the app still starts;
  `GET /api/health` reports `data.present: false`.
- **Health**: `GET /api/health` returns `status`, `version`, `git_sha`, which data files exist (never the path) and
  `demo` (true when the data directory holds the synthetic generator's marker file).
  Compose waits for the backend to be healthy before starting the frontend.
- **State** lives in the named volumes `bt_sessions` and `runs`; `docker compose down -v` deletes them.
- **Hardening**: both containers run non-root (backend uid 10001, nginx-unprivileged), `cap_drop: [ALL]`,
  `no-new-privileges`; the backend is not published to the host.
- **Proof in CI** (job "Containers (build, compose, layer scan)"): builds both images, starts the stack with an
  empty data dir, smoke-tests `/api/health` and the SPA through nginx, then
  `scripts/check_image_no_data.py` reads **every layer** of both images and fails on any `.parquet`/`.csv`/`.dbn`.
  Only files under `/opt/venv/lib/python3.11/site-packages/` are exempt (third-party test data), and only up to
  1 MB each; the scan prints how many it exempted and the largest. The job also runs the **demo profile**: asserts
  `/api/health` reports `data.present` and `demo` true, that a bars request for MNQ in the synthetic window returns
  bars, and that the data volume is read-only.
- **Not covered**: running with real data inside CI (there is none there), image publishing, TLS, multi-arch.

## Viz app

`python run.py review --config propbt/config/strategy.yaml` writes a run
bundle (`runs/<run_id>/`) for the local web viewer described in
`docs/archive/VIZ_SPEC.md` -- see `app/README.md` for how to run it.

## Third-party notices

The viz app's frontend bundles `lightweight-charts` (Apache-2.0, TradingView, Inc.) for the Prop Risk panel's chart. License text and attribution details: `THIRD_PARTY_NOTICES.md`.

## Status / caveats

- MES and MNQ are the primary targets for now. ZN's contract specs and the
  flat 5-contract position limit are wired into config
  (`propbt/config/contracts.yaml`, `propbt/config/prop_rules.yaml`), but
  ZN-specific strategy/engine testing is deferred.
- The source parquet files carry no symbol/expiration/instrument_id column,
  so contract-roll dates cannot be read from the data -- `estimate_roll_days`
  in `propbt/data/loader.py` is a calendar heuristic (days before the 3rd
  Friday of the contract month), not ground truth. Treat `roll_day` flags as
  approximate until the actual Databento roll rule is confirmed.
