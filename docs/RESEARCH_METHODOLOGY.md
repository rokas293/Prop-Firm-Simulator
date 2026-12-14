# Research methodology: the metric, and staying honest

Pointed to from `CLAUDE.md`. Why this framework exists and the two rules
(the headline metric, and the anti-overfitting guardrails) that keep its
answer honest.

## Goal

Build a research/backtesting framework to design and validate an
intraday futures strategy that can **pass a Topstep $50k Combine** (the
evaluation phase). Funded-account rules differ and are out of scope for
now — model the Combine only.

The framework's single most important output is an honest answer to:
*"Across many realistic Combine attempts, what % would this strategy
pass, and how?"* — measured **out-of-sample**. This is a research tool.
Passing an eval is path-dependent and easy to fake by curve-fitting; the
framework must actively guard against that (see below).

## The metric that matters

A single equity curve is nearly meaningless for eval design. The primary
report is a **Monte Carlo over Combine attempts**: simulate the strategy
starting on many different dates, each running until pass/fail, and
report:

- **% of attempts passed** (target hit AND consistency AND no MLL
  breach) — this is *the* number.
- Distribution of days-to-pass; distribution of fail reasons (MLL breach
  vs never reaching target).
- Per-trade expectancy (in $ and R), win rate, per-session and per-leg
  (continuation vs mean-reversion vs news) breakdown.
- Sensitivity of pass % to RR, SL size, contracts, and which legs are on.

## Anti-overfitting guardrails (treat as a hard requirement)

The plan is to iterate daily to "find something that works." That is
exactly the process that produces a curve-fit strategy that passes the
backtest and fails live. Build the framework so honesty is the default:

- **Chronological split:** reserve the most recent ~30–40% of data as an
  **out-of-sample (OOS) holdout** that is never used for tuning. Report
  in-sample and OOS pass % side by side, always.
- **Walk-forward** validation as the headline evaluation, not a single
  optimized run.
- **Parameter budget:** log how many free parameters a config has; warn
  loudly when it's high relative to the number of independent
  trades/sessions.
- **Realistic frictions on by default:** commissions, slippage (ticks),
  and no-look-ahead. Never report a "clean" fill result without
  frictions.
- Prefer configs that are **robust across neighbors** in parameter space
  over single sharp optima.

When a result looks good, the first question in any summary must be:
"Is this in-sample or out-of-sample, and how many parameters bought it?"

## Eval Lab: a strategy against random entries (#38)

`python -m propbt.eval_lab` asks one question of any registered strategy: does it pass the $50K Combine more often
than random entries taken at the same moments, sized by the same rule, with the same costs? In-sample only; there is
no out-of-sample option. It is E2's method without the session-open weld.

- **Attempts:** one starting every trading day, 60 days long. Intervals are moving-block bootstrap (L = 60,
  sensitivity 20 and 120) over start dates.
- **Random-entry baseline:** same signal bar, same level, same stop and target distances; only the side is a coin
  flip that depends on (seed, decision time). At least 20 seeds. The gap is the strategy minus the seeds' mean.
- **Best-of-N:** every config ever evaluated for a strategy, in any job, finished or not, is written to its register.
  The caveat counts them all, and the evidence rule asks the gap to beat every seed's best over all of them.
- **Each strategy keeps its own sizing rule.** A1 takes no trade when the risk cannot buy one contract; the skipped
  share is reported per config, because a small risk then trades only the narrow-range days (a selection, not just a
  smaller size).
- **An imported trade list** is replayed at fixed contracts (an export carries no stop), at our bars' prices, and is
  refused unless it reconciles with the export.
- **Parity before results:** the simulator is a second implementation of the engine, so no job runs without a
  certificate that the real engine and the simulator agree on every field, keyed by strategy, params, symbol, data
  version, rules and code. One fill is supplied by the parity module and not by the engine: the random side of a
  stop-entry breakout, which no engine order expresses.
- **Order of proof:** `e2-regression` (rebuild E2's published grid files byte for byte), `parity`, then `run`.

## Engine convention changed in R1 (read before comparing numbers)

Every offline metric recorded before R1 was produced under convention v1: the account marked at each bar's
close, no flat-by-16:10 holding rule, forced flattens at the close. From R1 the default is v2 (worst-point
marking, flat by 16:10 ET, flatten at the worse of the close and the crossing price). The two are **not
comparable**: a pass rate, a fail reason or a trade count before and after R1 differ for engine reasons,
not because the strategy changed. A before/after re-run (`reports/R1/research_report.md`) is the only
honest bridge, and an old number should be quoted with its convention. Walk-forward and Monte Carlo
settings in `evaluate.yaml` are demonstration-scale; their pass rates over a handful of attempts are not
estimates.
