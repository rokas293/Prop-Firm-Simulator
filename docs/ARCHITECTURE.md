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
    trades.py        # an imported TradingView list as a strategy
    sim.py           # numba simulator of the engine's per-bar loop; trusted only through parity.py
    parity.py job.py register.py results.py   # certificate, background jobs, best-of-N register, statistics
  reporting/
    metrics.py       # expectancy, win rate, per-session/per-leg breakdown, fail reasons
    plots.py         # equity curves, distributions
  tests/             # pytest: no-look-ahead, prop-rule edge cases, fills, tz/DST
  run.py             # CLI (typer/argparse)
```

Libraries: pandas or polars, numpy, pyyaml, typer, matplotlib, pytest.
Numba/vectorization optional later for speed. Keep the engine
deterministic and seedable.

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
