# E2 "Pass Lab": pre-registration

Written before any E2 result exists, and committed before any E2 simulation runs. The grid, sizing rules and parity
sample are code in `propbt/research/pass_lab/grid.py` and `policy.py`, committed with this file. Any later change is
recorded as a dated amendment below and never edited in place.

## 1. Question and metric

How often does a Topstep $50K Combine pass under aggressive, few-trade approaches, how fast, and does the session-open
strategy beat random entries at the same sizing?

- **Headline: the pass-rate gap**, strategy minus the mean of the null seeds, for the same config on the same start dates.
- Pass rate and accounts per pass are reported beside it. The top raw pass rate is never presented as the result.
- Everything here is **in-sample**. Nothing in this experiment can show that an edge is real out of sample.

## 2. Data

- MNQ and MES 1-minute bars, reported separately. In-sample only, 2021-07-16 → 2024-10-13.
- **The cut is 2024-10-13 22:00 UTC** (18:00 ET), the open of trading day 2024-10-14. A calendar-date cut would leak
  Sunday-evening bars that belong to the OOS period.
- OOS (from 2024-10-14) and the lockbox (from 2026-01-15) stay untouched. All E2 code reads bars through
  `guard.load_in_sample`, which filters rows at the parquet read. A test fails if another module in the package reads
  bar files directly.
- **Scope of the guard:** E2 only. The app's manual replay can still reach those dates. The global lockbox guard is
  still to be built, by E1.

## 3. Strategies

- **A. Session-open strategy.** `strategy_session_open.yaml`, continuation and mean-reversion legs, news off, with the
  file's stops: continuation 10 pt, mean-reversion 8 pt, on both instruments. These stops were never tuned for E2.
- **B. Null.** The same signal times, stops, targets, sizing, costs and rules, with the direction replaced by a coin
  flip. 20 seeds (0–19). The flip is a pure function of (seed, decision time), so a skipped signal cannot shift the flips
  after it. "Zero edge" means zero gross edge: the null still pays costs and is expected to lose them.
- **C. Filtered to E1's top bucket.** After E1. Only the hook exists (`entry_filter`); requesting C raises an error.

## 4. Grid

| Dimension | Values | Count |
|---|---|---:|
| Risk per trade | $250, $500, $750, $1,000, $1,500 | 5 |
| Target (applied to both legs, TP = stop × R) | 1, 1.5, 2, 3 R | 4 |
| Max trades per day | 1, 2 | 2 |
| Daily profit stop | none, $1,500 | 2 |
| Daily loss limit | on ($1,000), off | 2 |
| Consistency | 50%, 55% | 2 |
| Session arm | first signal of day, NY open only | 2 |

**Nominal configs: 5 × 4 × 2 × 2 × 2 × 2 × 2 = 640 per instrument.**

Attempts: 640 × 2 instruments × 21 runs (A plus 20 null seeds) × 779 starts = **20,939,520**.

**Session arms.**
- `first_signal`: every signal from all three sessions is eligible, in time order. The first signal of nearly every
  trading day is the Asia continuation at about 20:03 ET, so this arm mostly tests Asia. Its session share of trades is
  reported.
- `ny_only`: only signals decided on bars in the NY session window (09:30 ET onward), from either leg.

**Duplicates.** The nominal count overstates the number of different experiments.
- With max 1 trade, the profit stop cannot act (a structural duplicate in each arm).
- On MNQ, $1,000 and $1,500 size identically (50 / 50 contracts).
- Structural upper bounds on distinct configs: **MES 480, MNQ 384**.
- Further duplicates arise at run time, for example when the stop is out of reach or no attempt ever meets the
  consistency line. Configs with identical per-start outcomes are detected by hash, counted, and collapsed in every
  ranking ("≡ n configs"), keeping the first in `all_configs()` order. The distinct count is reported.

**Sizing.** `contracts = floor(risk / (stop_pts × $/pt))`, at least 1, at most 50 micros.

| Risk | $250 | $500 | $750 | $1,000 | $1,500 |
|---|---:|---:|---:|---:|---:|
| MNQ (cont / MR) | 12 / 15 | 25 / 31 | 37 / 46 | 50 / 50 | 50 / 50 |
| MES (cont / MR) | 5 / 6 | 10 / 12 | 15 / 18 | 20 / 25 | 30 / 37 |

- Cap and 1-lot-floor events are logged per config. With these stops the floor cannot bind and is expected to read 0.
- Costs are not in the formula, so realized losses exceed the risk: a stopped MNQ continuation contract costs $22.30, not
  $20.00. 50 MNQ therefore loses $1,115, and with the DLL on, the DLL fires before the stop.

## 5. Entry rules

Applied in `policy.py`, on each bar where the engine calls the strategy. The legs always run first.

1. A signal is dropped if a position is open. It does not use a trade slot.
2. If both legs fire on one bar, only the continuation signal is considered.
3. Max trades per day counts orders sent, per engine trading day.
4. The profit stop blocks new entries once realized P&L since the day's first bar is at or above $1,500. It never
   flattens. **It does not guarantee consistency:** a single $1,000 × 3R win makes a $3,000 best day, which raises the
   effective target to $5,455.
5. No decision from 16:09 ET until the 18:00 reopen. An order decided then would be refused, or would fill at the reopen
   on the next trading day.
6. The session arm is applied, then the direction (null only), the size and the target.

## 6. Simulation

- **Starts.** One Combine per in-sample trading day, in rolling starts. 839 wall-clock trading days give **779 starts**:
  the partial first day is dropped (no prior bar), and the last 59 are dropped so that every attempt has its full window
  in-sample. MNQ and MES are built separately but have the same count.
- **Horizon.** Pass, fail, or 60 wall-clock trading days (`timeout`). A day with bars counts whether or not it traded.
- **Warm-up.** 5 calendar days of context before the start, as in `run_combine_attempt`.
- **Rules from the engine.** Convention **v3** (v2 plus the 50-micro cap at 10:1; under v2 anything above 5 contracts is
  rejected). Worst-point MLL, $2,000 EOD trailing, frozen at $50,000 once EOD balance reaches $52,000. DLL lock. Flat by
  16:10 ET. Consistency as a rising target. Commission $1.30 round turn, 1 tick adverse slippage on market and stop fills.
  `propbt/engine/` and `propbt/strategy/` are not edited.
- **Speed.** Signals are recorded once with the real engine. A numba simulator then replays sizing and rules over the
  cached signals and a shared OHLC array. It is only trusted if it passes section 8.
- **Frozen inputs.** `docs/experiments/E2_inputs.json` records the base commit and sha256 of the engine, strategy, data
  and rule code, `strategy_session_open.yaml`, `prop_rules.yaml`, `sessions.yaml`, `contracts.yaml`, `execution.yaml`,
  `guard.py`, `grid.py`, `policy.py` and the two bar files, plus the Python, numpy, pandas, pyarrow and numba versions.
  Every runner calls `freeze.require_frozen()` first and refuses to run on any difference. A deliberate change needs a
  dated amendment here and a new manifest.
- **Backend sample runs** (the dashboard's "open in replay") read bars through `load_in_sample` too, and their windows
  come from the same start-date list, so they cannot reach OOS.

## 7. Outputs per config

Pass rate with 95% CI. Accounts per pass (1 / pass rate, undefined at 0). Median and p90 days and trades to pass.
Fail-reason split. Strategy-minus-null gap with 95% CI. Optional user-entered cost per account → cost per pass (no price
is hard-coded).

- **Denominator:** all 779 starts. Timeouts count as not passed.
- **Fail reasons:** `mll` = MLL breach with no DLL lock in the attempt. `dll_dead` = MLL breach after at least one
  DLL-locked day. `timeout` = unresolved at 60 days. With the DLL off, `dll_dead` is 0 by construction. The share of
  timeouts that hit the profit target but never met the consistency line is reported separately.
- **Bootstrap.** Moving-block over chronological start dates, 2,000 resamples, fixed seed 2, percentile CI.
  - **L = 60 is primary.** It is the attempt horizon. It does not make blocks independent: two attempts started either
    side of a block edge share almost all their days. If overlap correlation is triangular over 60 days, L = 60 captures
    about 2/3 of the long-run variance, so the CI could be about 18% too narrow for configs that run the full horizon.
    Condition 2 of the evidence rule does not use this CI.
  - **L = 20 is a sensitivity check**, because aggressive configs mostly resolve in a few days. It never promotes a result.
  - **L = 120 is reported beside them**, as a check on that under-coverage. It never promotes a result.
  - The same resample indices are used for every config and seed of an instrument, so the gap is paired.
  - Null seeds are held fixed; only start dates are resampled. **The CI therefore omits the coin-flip variance of the null
    mean.** The selection benchmark (section 9) is what covers that.
- **P(≥1 pass within k accounts), k = 1..10, is chained.** From each start date, the next account starts on the trading
  day after the last one ends. An account may only start on one of the 779 start dates, so every account's outcome is
  fully observed; a chain ends when its next start would fall past the list. Two estimates are computed, because the
  chains that end early are the slow ones and the censoring is not independent of outcome:
  - **Primary, across all starts:** a Kaplan-Meier estimate. The hazard at account j is passes among all chains that
    reached account j without a pass, and P(k) = 1 − ∏(1 − hazard_j) for j ≤ k.
  - **Check, on a fixed set:** the 239 start dates (index ≤ 238) whose chains cannot be censored through k = 10 whatever
    happens, because 9 accounts use at most 540 days. No outcome selects this set, but it only covers 2021-07 → mid-2022.

  The independent formula `1 − (1 − p)^k` is shown only as a reference line, because it overstates the result when losses
  cluster in time.
- **Neighbours.** For each top config, the gap at the adjacent risk and target values, reported beside it (secondary).
- **Descriptive only:** strategy A's long fraction; gap by calendar year of the start date. Neither can promote a result.
- **Not a profitability claim.** Accounts per pass and cost per pass stop at passing the Combine. The funded phase is not
  modelled, and a pass is not money earned.

## 8. Parity (mandatory, before the grid runs)

The fast simulator must match the real engine with the real legs.

- **What "match" means.** Identical verdict, fail reason, pass or fail day, day-log count, fill count and fill types.
  Final balance within $0.000001. The aim is bit-identical, and the number of attempts that are not is reported. A float
  difference that flips a threshold shows up as a verdict mismatch, so the tolerance cannot hide it.
- **Sample:** the 12 cases in `grid.PARITY_CASES` (6 per instrument, covering A and B, both arms, DLL on/off, 50/55%,
  stop on/off, 1–2 trades, every risk and target) × 50 start dates evenly spaced through the 779.
- **Stages.** Any mismatch at any stage stops the work and is reported.
  1. Every 5th of the 50 first (12 × 10).
  2. **Targeted, with a 5-day horizon** so they are cheap: each case started on the trading day before each of the three
     phantom Sundays, each early close and each spring DST change in-sample (found from the timestamps at run time), plus
     the last start date.
  3. The remaining 40 per case, detached.
- **Signal cache, tested on its own.** The real legs, with no policy and no simulator, run over the first 2 trading days
  from every 5th start date (156 per instrument). Their signals must equal the cache exactly. The monthly-chunked
  recording must also equal an unchunked run over the same 2 months.
- **Required event coverage,** counted and reported in `docs/experiments/E2_parity.md`: DLL lock with a position open, MLL
  breach at a crossing price, target hit then a later consistency pass, timeout, cap-bound sizing, null flips on both legs,
  same-bar entry and stop, flat-by flatten, a trade on a phantom night, and a gap-day flatten. An event the real sample
  does not reach at least once must be covered by a synthetic pytest case against the real engine, and the report says
  which were. Broker rejections are expected to be 0, since the policy never sends a refusable order, and are compared too.
- **If parity cannot be made exact, the work stops and is reported.** The engine cannot stand in for the grid (about
  2.5 s per simulated day, for 20.9M attempts), and the grid is not shrunk quietly.
- A smaller version runs in pytest, so a later engine change fails the gate.

## 9. Selection and interpretation

**This is best-of-many, in-sample.** The Top-10 is ranked by gap, not raw pass rate, and always carries the caveat: "best
of 640 configs, in-sample: optimistic until OOS confirms." (Per instrument; 1,280 nominal across both.)

**Distinct configs.** Computed once per instrument. Two configs are the same only if their full per-start outcome vectors
(status, fail reason, end day, fill count, final balance rounded to the cent) are identical for strategy A **and all 20
null seeds**. Strategy A's ranking and the benchmark use this same set.

**Selection benchmark.** Each null seed s in turn plays "strategy": its gap in a config is its pass rate minus the mean of
the other 19 seeds, and its value is its largest gap over all distinct configs.
- **Per instrument:** 20 values, compared with strategy A's largest gap on that instrument.
- **Pooled, for the top-3 pick:** for each s, the largest gap over the distinct configs of both instruments, compared with
  A's largest over both. MNQ and MES share dates and the same flips at the same timestamps, so they are not independent.
- It is coarse. With 20 seeds it cannot resolve a p-value below 1/21 ≈ 4.8% per instrument, and at most about 9.5% across
  both. It compares against 19 seeds rather than 20, which slightly widens it. It also assumes strategy A's noise behaves
  like a coin flip's. A's directions may be persistent, in which case A could beat it more often than 1 in 21 by chance.

**Evidence rule, per instrument.** A config counts as in-sample evidence only if both of these hold:
1. the L = 60 gap CI excludes zero, on the positive side;
2. its point gap exceeds the largest of the 20 benchmark values for its instrument.

L = 20, L = 120 and neighbours are reported beside it and cannot promote a config. Because condition 2 is a single
threshold across all configs, low-risk configs with low variance can rarely qualify: the rule mostly has power at
high-variance configs.

- **Both instruments are always reported.** If a config qualifies on one instrument, its gap on the other is shown beside
  it and the result is labelled "one instrument only". Agreement between them is not independent confirmation.
- **A negative gap is reported as such,** as information that the strategy did worse than random entries.
- If no config qualifies on either instrument, the headline is: "no in-sample evidence that the strategy beats random
  entries at any tested sizing." A high raw pass rate does not change that.

**Top 3 for OOS.** Highest gap across both instruments, de-duplicated, ties to the higher L = 60 CI lower bound. They are
named in a dated addendum before any OOS run, and that run is separate, single, and only after E1 completes. It is not
part of this work. Naming a top 3 does not mean they count as evidence.

## 10. Known engine issues (replicated, not fixed, in E2)

Both change results in only a few places, and both are reproduced so that the fast simulator matches the engine. Each
gets a separate engine fix later, with golden accounting. E2 reports **how many grid attempts each one touches**.

1. **Gap-day stale balance.** From reading `stepper.py` and `prop_rules.py`: when the flat-by time falls in a data gap (an
   early close), the flatten is applied on the first bar after the gap. If that bar opens a new trading day, the tracker
   closes the old day with its stale `_last_balance`, so the flatten's P&L lands on the new day. The same stale read
   applies to any flatten on a day's last bar. To be demonstrated in `E2_parity.md`.
2. **Phantom fall-back Sunday.** Found while writing this file's tests. `add_trading_day` adds 24 absolute hours to a
   tz-aware midnight, so on a fall-back Sunday the bars from 18:00 to 23:59 ET are labelled as a trading day that does
   not exist. In-sample this is 2021-11-07, 2022-11-06 and 2023-11-05 (360 bars each): 842 engine labels against 839 real
   trading days. That night is split in two, so the DLL and the EOD stamp reset at midnight, trade slots reset too, and
   `session_anchor_utc` resolves the Sunday's Asia anchor to Saturday. The review below confirmed on a synthetic Sunday that
   the Asia signal fires twice: at 20:00 ET against Friday's close, and again at 00:00 ET. The 60-day horizon and the 779
   starts use wall-clock days and are not affected, but attempts running through those nights are: the three nights fall
   inside the windows of up to about 180 starts (about 23%), and matter only if the attempt is alive and trades that night.

## 11. What has already been seen

- **The strategy was seen to lose.** R1 and R2 report about −0.08 to −0.10 R per trade in-sample at 1 contract, and 0
  Combine passes.
- **OOS and lockbox were not clean before E2.** R1 and R2 ran aggregate backtests over 2024-10-14 → 2026-07-15. Aggregate
  expectancy there is known to be negative (`reports/R2/research_report.md`).
- **During E2 planning,** the timestamp column of the MNQ and MES files was read, including OOS and lockbox dates, to count
  trading days. No prices were read; only counts and the file's date range were printed.
- **E2's input manifest** hashes the raw bytes of both bar files, which includes OOS and lockbox rows. Nothing parses them.
- **No E2 grid dimension has been simulated.** The R values, sizing, trade limits, stops and session arms were chosen
  without running them.
- **OOS is not clean for strategy A,** because of the aggregate runs above. A later OOS "confirmation" is weaker than one on
  unseen data.

## 12. Priors and power

- **Raw pass rates will look high and mean nothing alone.** A no-edge walk reaches +$3,000 before −$2,000 at most 40% of
  the time (2,000 / 5,000), less after costs and trailing.
- **The most likely result is a gap near zero.** Costs are about 0.05–0.14 R per trade, which explains most or all of the
  measured loss, so the gross edge is near zero.
- **Power is low.** 779 overlapping starts at L = 60 are about 13 independent blocks. The rough expectation is a gap CI of
  ±10–15 points, so small true gaps cannot be told from zero. A null result here does not rule out a small edge.

## 13. Review

`research-skeptic` reviewed the draft of this file before any simulation. Sections 6–11 above were then changed in response.
Its verdict was "sound and honest, commit-ready after the (a) fixes, with no grid change." Its findings, and what was done:

| Item | Finding | Resolution |
|---|---|---|
| (a) 1 | Inputs read live and not hashed | **Done:** `E2_inputs.json`, `freeze.require_frozen()` (section 6) |
| (a) 2 | Benchmark and evidence rule underspecified | **Done:** joint dedup, pooled definition, one-instrument and negative-gap rules (section 9) |
| (a) 3 | "Exact" undefined; 50 starts exercise rare events weakly | **Done:** match definition, targeted stage, event coverage, separate signal-cache test (section 8) |
| (a) 4 | Chained-account denominator drifts with informative censoring | **Done:** Kaplan-Meier primary, fixed-set check (section 7) |
| (b) 1 | "Blocks share no days" is false; L = 60 CI may be too narrow | **Done:** corrected, L = 120 reported, not a veto. L = 60 stays primary |
| (b) 6 | Consistency failures hidden inside timeouts | **Done:** reported separately (section 7) |
| (b) 7 | Guard test too narrow | **Done:** recursive, wider word list, includes `reports/E2/` runners |
| (b) 9 | No long fraction or per-year view | **Done in part:** both reported as descriptive. Non-overlapping starts not added |
| Check 8 | Pass is not profit | **Done:** stated in section 7 |
| (b) 2 | Placebo that keeps strategy A's directional structure | **Open, for the owner before the grid runs** |
| (b) 3 | Per-trade gross-R test, A vs null, on cached signals | **Open, for the owner before the grid runs** |
| (b) 4 | OOS success criterion not written down | **Open, for the owner before any OOS run** |
| (b) 5 | Cost stress on top configs; cost per account vs months billed | **Open, for the owner before the grid runs** |
| (b) 8 | Studentized max-T, so low-variance configs can qualify | **Open, for the owner before the grid runs** |

Its single most likely way for a result to be wrong: strategy A's directions are persistent, so A is not exchangeable with
coin flips and beats the benchmark more often than 1 in 21 with no edge; or the simulator diverges from the engine at a
rare event not in the parity sample. Its test: a placebo that keeps A's structure, plus the stronger parity now in section 8.

Any open item adopted before the grid runs is added as a dated amendment below. An amendment made after results exist must
say so.

## 14. Amendments

### Amendment 1, 2026-11-03: before any grid run

Made after the parity job and before the grid. No grid dimension, seed, start date, bootstrap setting, statistic or evidence
rule changed. A one-config timing test was run, printing timings only, and its output was deleted unread.

1. **Manifest extended.** `signals.py` and `fastsim.py` were added to `freeze.TEXT_FILES` once written, and `E2_inputs.json` was
   regenerated. They did not exist at Commit A, so Commit A could not hash them. Commit B is the point from which they are
   frozen.
2. **Simulator changed once between parity runs.** `EV_TARGET_HIT` was added for the section 7 fail split. Stage 1 was re-run:
   every outcome field was identical on all 120 attempts. Details are in `E2_parity.md`.
3. **Parity outcomes were seen.** Totals of 136 passed, 892 failed and 232 unresolved of 1,260 parity attempts, by stage. These
   mix strategy and null, come from cases chosen for coverage, and include 660 attempts of only 5 days, so they estimate no
   pass rate. No gap was computed. Individual rows were also printed while debugging and diagnosing the crash.
4. **The parity job crashed once and was resumed.** A machine-wide memory shortage killed stage 2 at 405 of 480 attempts, and the
   runner script wrongly reported success. That was caught from the record counts and fixed, and the job resumed. Details are in
   `E2_parity.md`.
5. **Engine issues.** As section 10 says, neither is fixed. Parity replicated both.
6. **Planning disclosure, adding to section 11.** The timestamp read there was done by a throwaway script in the session's scratch
   directory, written during plan mode. The plan-mode rule allowed only the plan file to be written. The script read no prices
   and is not part of E2.
