# propbt engine architecture & conventions

Pointed to from `CLAUDE.md`. Covers the Python backtesting engine
(`propbt/`) only — the FastAPI/React viz+replay app has its own specs
(`docs/archive/VIZ_SPEC.md`, `docs/archive/FXR_SPEC.md`) and is not duplicated here.

## Architecture

Python 3.11+, event-driven. Vectorize data prep; loop bar-by-bar for the
engine (so path-dependent prop rules and no-look-ahead are trivially
correct). Layout:

```
propbt/
  config/            # YAML configs (data paths, sessions, strategy params, prop rules)
  data/
    loader.py        # Databento ingest -> tidy UTC DataFrame
    resample.py      # 1m -> higher TF
    sessions.py      # session windows, fair value, tz handling, roll flags
    news.py          # news_events.csv loader
  engine/
    events.py        # bar/signal/order/fill types
    broker.py        # fills, slippage (ticks), commissions, position & contract limits
    portfolio.py     # equity curve (realized + intraday unrealized)
    prop_rules.py    # Topstep MLL trail, daily loss lock, target, consistency
    stepper.py       # EngineStepper: the per-bar loop (fills -> mark -> prop rules -> strategy),
                     # fed bars in batches; enforces execute-at-t+1. Shared by the offline
                     # backtest and Autopilot, so they are one computation
    backtester.py    # run_backtest = tag the frame, then step the engine until done
    decisions.py     # DecisionLog: write-only record of what a strategy saw at each decision
                     # (entry / skip / exit); attached or not, it changes no fill or number
  strategy/
    base.py          # Strategy interface: on_bar(state) -> orders
    session_open.py  # continuation + mean-reversion legs
    news_spike.py
    opening_range.py # A1: opening-range breakout (stop entries)
  sim/
    combine.py       # simulate a full Combine attempt from a start date
    monte_carlo.py   # many attempts over rolling/sampled start dates -> pass %;
                     # also resamples a *realized* trade sequence (no strategy to re-run)
    walk_forward.py  # in-sample optimize, out-of-sample validate
  eval_lab/          # any strategy vs random entries over rolling Combine attempts (docs/RESEARCH_METHODOLOGY.md)
    strategies.py    # registry: how a strategy's signals are recorded from the real engine, sized and replayed
    trades.py        # an imported TradingView list as a strategy (fill mode "bar" or "level", see below)
    level_fills.py   # the "level" mode's matcher: a TradingView fill's level -> the first of OUR minutes that reaches it
    sim.py           # numba simulator of the engine's per-bar loop; trusted only through parity.py
    parity.py job.py register.py results.py   # certificate, background jobs, best-of-N register, statistics
    screen/          # stage 1 natively: idea.py (the logged `screen` block + committed-first checks), registry.py,
                     # report.py (kill rules, per-year table, bootstrap CI), run.py, chain.py (parity + sweep), queue.py
  reporting/
    metrics.py       # expectancy, win rate, per-session/per-leg breakdown, fail reasons
    plots.py         # equity curves, distributions
  tests/             # pytest: no-look-ahead, prop-rule edge cases, fills, tz/DST
  run.py             # CLI (typer/argparse)
```

Libraries: pandas or polars, numpy, pyyaml, typer, matplotlib, pytest.
Numba/vectorization optional later for speed. Keep the engine
deterministic and seedable.

### The native screen (stage 1)
`python -m propbt.eval_lab screen STRATEGY --instrument MNQ [--dry-run] [--chain]`, `chain STRATEGY`, and
`screen-queue ID [ID ...] [--chain]` (detached, memory-aware via `workers.run_tasks`, resumable). An idea is run only if its
`screen` block in EXPERIMENT_LOG.md is committed in HEAD and unchanged, its `params_hash` matches the strategy now, the
instrument is listed and no result exists yet; the result is appended under the entry (never edited in). A `cross-check`
idea never changes its stage-1 verdict and never chains. A chain needs a surviving screen, a `chain:` grid in the block and an
`EvalStrategy` in `eval_lab/strategies.py`; that file is hashed into every parity certificate, so adding one is a separate,
logged step followed by `e2-regression`. The screen package is outside every hashed file list so that it never invalidates a
certificate. Kill rules and the A2 port: EXPERIMENT_LOG.md.

### Imported TradingView lists: two fill modes
`python -m propbt.eval_lab import FILE --tz ZONE --symbol MNQ --bar-minutes 5 [--fill-mode auto|bar|level]`; the mode
used is printed, returned by the API (`fill_mode`) and stored in the manifest with the evidence behind `auto`.
- **bar** fills at the open of the entry chart bar and the close of the exit chart bar, on our bars. For a strategy
  that trades at bar open and close.
- **level** is for a strategy that fills on a level inside the bar (a stop entry, a stop, a target). Each exported
  level is looked for on our 1-minute bars: a price offset between TradingView's series and ours is measured per day
  from the export's own levels (0 when 0 fits; a non-zero offset only when a neighbouring day agrees on one), the
  fill is the first minute inside TradingView's bar whose range reaches the level, and nothing earlier can fill. A
  level never reached is listed as unmatched with its reason, never guessed. Entries are stops (a minute that gaps
  through fills at its open, as the engine does; so does a stop price had already crossed when TradingView's bar
  began); limit-type entries are unmatched. An exit adverse to the entry is a stop, a favourable one a target; an exit
  whose level was already reached before TradingView's exit bar (a flat at the session close) is a scripted close at
  the last minute before that bar. In replay the entry is a STOP order at the level with the exit as its stop or
  target price, so the engine and the simulator fill it where the matcher said (`tp_points` is a per-signal target
  for it). Acceptance counts an unmatched trade as a miss and is taken outside roll weeks; roll weeks are reported.
- **Unmatched trades are not dropped** (a list that left them out would read better than its own export). Each is kept
  in the manifest (`unmatched_trades`) flagged "unmatched (TV prices)" and enters every total at TradingView's own
  points; the report gives the totals both ways (`totals.all_trades`, `totals.matched_only`), the unmatched share of
  trades and of absolute P&L, and the refusal limits (`UNMATCHED_LIMITS`: 5% of trades, 10% of absolute P&L). In the
  account it is a realised amount, not a fill: `run.event_credits` works out `(points - 2 slippage) x point value x
  contracts - commission` once, for the simulator (`SignalArrays.event_bar_i/event_usd`, credited at the start of the
  bar, before the bar's start balance is read) and for the engine (`cash_events` on `EngineStepper`, same moment). A
  loser is credited whole on its entry bar and a winner on its exit bar, the order that is harder on the account's
  rules. **No path inside the trade is modelled** (a winner's drawdown before its exit is not), and a credit does not
  count toward `max_trades`. A random-entry run flips such a trade's direction by the same coin as the others. The
  parity gate covers it (`trade_priced_from_export`).

## Conventions

- Money in account-currency USD; price distances in points; risk in R.
- All times tz-aware UTC internally; convert only at session boundaries
  and for display.
- Config-driven, no magic numbers in logic.
- **Orders live for one bar.** A resting order is one the strategy submits again
  at each close. `oco_group` orders cancel each other (both reached in one bar:
  the trigger nearer the open fills). When one bar could have gone either way
  the worse result is booked: a stop beats a target, and an entry bar can stop
  the position out.
- **A stop entry the market gaps through fills at the bar's open**, not at the
  trigger, then takes the usual adverse slippage (`Broker._try_fill_entry`;
  pinned by `tests/test_stop_entry_gap.py`).
  - Changed in v0.3 (#37). Before, it filled at the trigger, a price the market
    never traded. No strategy used stop entries then, so no recorded result
    moved.
  - A stop-**loss** the market gaps through still fills at the stop price. This
    is a known optimism, left alone because changing it would move recorded
    results.
  - **The manual (FXR) sim broker does not share this code** and did not change.
    `app/frontend/src/chart/simBroker.ts` is a separate TypeScript
    implementation that fills a stop at its order price, gap or not, with no
    slippage (its documented F3 convention). A manual stop entry over a gap is
    therefore filled more kindly than the engine would fill it.
- Every engine/strategy change ships with a test. No-look-ahead and
  prop-rule tests are mandatory and must stay green (run via the
  `verifier` subagent — see `CLAUDE.md`).
- Commit small, phase by phase (see `docs/archive/BUILD_PROMPTS.md`).
- **Engine convention is explicit (R1).** How the account is judged lives in
  `propbt/engine/convention.py` (`V1` frozen close-marked, `V2` worst-point +
  worse-of flatten; default `V2`) and is stamped on everything an engine run
  produces (`engine_convention`). Never compare numbers across versions without
  saying so; `golden` fixtures exist for both (`engine_golden_g10`,
  `engine_golden_g10_v1`) and are `-text` in `.gitattributes`.
