# EXPERIMENT_LOG.md — strategy iteration log

The point of this file: keep your daily tuning honest and reversible. Every time you change the strategy config and run an evaluation, you add one row. Judge on **out-of-sample (OOS)**, always. If you can't explain *why* a change helped, treat the improvement as suspect (likely overfit).

## Rules

- One row per evaluated config. Never overwrite a row — append.
- The number that matters is **OOS pass %**, not in-sample. If IS looks great and OOS doesn't move (or drops), you overfit — revert.
- Change **one thing at a time**. If you change three params at once, the row is noise.
- Record the `run_id` (from the run bundle) so you can reopen the exact result in the viewer.
- Write a one-line **hypothesis before** the run and a one-line **verdict after**. If you can't state a hypothesis, don't run it.
- `git commit` the config with the same note, so config history and this log line up.

## Columns

| Date | run_id | Instrument | Change (one thing) | Hypothesis | Params # | IS pass % | OOS pass % | OOS expectancy (R) | Verdict |
|------|--------|-----------|--------------------|-----------|----------|-----------|------------|--------------------|---------|

- **Params #** = free-parameter count (from meta.json). Watch it climb — more params that only help IS = overfitting.
- **Verdict** = KEEP / REVERT / INCONCLUSIVE, plus a few words why.

## Log

| Date | run_id | Instrument | Change (one thing) | Hypothesis | Params # | IS pass % | OOS pass % | OOS expectancy (R) | Verdict |
|------|--------|-----------|--------------------|-----------|----------|-----------|------------|--------------------|---------|
| 2026-08-02 | _baseline_ | MNQ | Baseline (MES-tuned SL points) | Reference point only | — | — | — | ~+0.00 (London) | BASELINE |
| _(next)_ | | MNQ | Widen SL points to fit MNQ price scale | Stops are clipping noise (high MFE trades exiting at SL per V3 scatter) | | | | | |
| 2026-11-30 | E2 (`reports/E2/results/pass_lab.json`) | MNQ, MES | **E2 Pass Lab closed.** 640 configs per instrument, session-open strategy vs 20 random-entry seeds, in-sample only | The session-open strategy passes a Topstep $50K Combine more often than random entries at the same sizing | — | best raw 24.1% MNQ / 23.4% MES (random: 21.5% / 21.7%) | not run | n/a | **CLOSED, no edge.** No in-sample evidence of beating random entries at any tested sizing: every gap CI includes zero (best-config gap +2.6 pts MNQ, +1.7 pts MES; largest gap in the grid +8.7 pts MNQ, +2.1 pts MES, also CI spanning zero). Not eligible for OOS. OOS (from 2024-10-14) and the lockbox stayed untouched. |
| 2026-11-30 | E1 | MNQ, MES | Confluence study plus the global lockbox guard that E2 referenced | n/a | | | | | **DROPPED, never built.** E2's Strategy C (filter to E1's top bucket) stays a stub that raises. |

## Closed experiments

- **E2 (Pass Lab), closed 2026-11-30.** Headline: *no in-sample evidence that the strategy beats random entries at any tested sizing.* The best raw pass rate (about 24%) is not the result; the gap to the random-entry null (about 22%) is, and its CI includes zero. Pre-registration: `docs/experiments/E2_prereg.md`. Results and parity: `docs/experiments/`. Commit `02e0550` is the last E2 commit.
- **E1, dropped 2026-11-30.** Never run.
- **E2's frozen root paths no longer apply (2026-11-30).** After E2 closed, the market data moved from the project root to the git-ignored `data/` folder (`PROPBT_DATA_DIR`), and `propbt/config`, `propbt/data` and `propbt/research/pass_lab/freeze.py` changed with it. So the hashes and root file paths in `docs/experiments/E2_inputs.json` and `E2_prereg.md` describe the E2 checkout (`02e0550`), not the current tree, and the live "repo matches the manifest" test was removed. Those files are history and are not edited.
- **E2 stays a data version 1 result (decided 2026-12-10, #47).** Today's data (version 1) holds each MNQ/MES contract until it expires, so expiry-week bars are thin and expiry Friday has no New York session; 7.2% (MNQ) and 7.3% (MES) of the in-sample signals fall in expiry weeks. E2 will not be re-run on the planned volume-rolled version 2, and the effect on its pass rates was not measured.

## Data version 2 re-run (#47) — logged 2026-12-10, before any version 2 result

- **One change: the bars.** Data version 2 (MNQ/MES rolled by volume, `docs/data/DATA_V2_CHECK.md`) against version 1. No strategy, config or rule changes.
- **Re-run, in-sample only, both versions side by side:** A1 (the logged rule, and the TradingView-aligned timing); the R2 strategy and session-open configs (one backtest with the Combine rules and one that cannot end, the 90-day attempts, the sampled 365-day MNQ attempts, the walk-forward's in-sample grid). Out of sample and the lockbox are not run.
- **Expectation:** numbers move only through the 13 in-sample expiry weeks (thin expiring contract before, no New York session on expiry Friday).
- **Fixed in advance:** A1's kill stands whatever version 2 shows, and nothing is tuned or revived from this comparison.
- **E2 is not re-run** (decided earlier). Version 2 does not become the default with this.
  - *Update 2026-12-11:* version 2 became the default for new sessions and runs (`default_version: 2`) after this re-run. E2 is still not re-run and still reads version 1 only; the Eval Lab (#38) is the version 2 successor.
- **Result (2026-12-11, `docs/experiments/data_v2_rerun.md`, 504 jobs, in-sample only):**
  - **Version 1 reproduces the published numbers exactly** (R2 report and A1 validation: trade counts, nets, Combine failure days, attempt tallies, walk-forward).
  - **Every trade that differs is in an expiry week** (by trading day: the Sunday evening opening the week belongs to it). The bars differ on no other trading day.
  - **A1 (logged rule): 821 trades, PF 1.104, +$7,231 on version 1; 834 trades, PF 1.102, +$7,186 on version 2.** Below the 1.15 line on both. **The kill stands.** Nothing tuned.
  - **R2: nothing changes in kind.** All four single backtests under the Combine still fail on the loss limit (MNQ lasts 21 to 29 days longer, MES 8); no attempt passes on either version (0 of 448 90-day and 0 of 40 365-day attempts); the walk-forward picks the same point. The largest move is MES's unending trade list: -$13,949 to -$12,523 (PF 0.860 to 0.874), still negative.
  - Version 2 does not become the default with this.

## Data disclosures

- **2026-12-10, #47: volume figures from out-of-sample and lockbox dates were seen** while data version 2 was being planned and checked (Claude, in a session with the owner).
  - Next/current-contract volume ratios on the day that decided each roll from December 2024 to June 2026, and day by day around the September 2025 and March 2026 rolls (2025-09-15 to 19, 2026-03-16 to 20). March and June 2026 are lockbox dates.
  - Volume as a percentage of a typical day for the degraded weekdays 2025-09-17, 2025-09-24, 2025-11-28 and 2026-03-16 (lockbox). The 2026-03-16 figures were also in the first version of the check report (kept in the history of PR #51).
  - Not read: prices, trades or results. The roll calendar is built from volume over the whole range, lockbox included; only its dates are committed.
  - Nothing was tuned on these figures: the volume rule was chosen before the contract files were downloaded, and the degraded-day rule reads timestamps only. The check report now gives lockbox dates as bar counts and gaps only.

## Strategy funnel (ROADMAP Track A)

Every idea is logged here **before** it is tested, including the ones that die. Stages: Pine screen (in-sample only) → platform judge vs random entries → fresh-data test → paper trade → eval gate.

**Stage 1 on the platform (from 2026-12-21).** The native screen (`python -m propbt.eval_lab screen`, being built) runs an idea at 1 contract, in-sample, data version 2, after costs, and applies the kill rules below. It refuses to run unless the idea's entry holds a `screen` block that is committed (in the branch's HEAD) before the run, and it appends its result under the entry. Kill rules, as logged for every idea so far plus one made precise here:
- fewer than 200 trades;
- profit factor below 1.15 after costs;
- **one year carries the result: the best calendar year's net P&L is more than 50% of the total net profit** (checked only when the total is positive; partial years are shown as they are, not scaled). The earlier entries said "one year carries the result" without a number; A1 and A2 were both killed on profit factor alone, so this definition changed no verdict.
A survivor of the screen is **not** an edge: it is an idea allowed into the Eval Lab. Ideas with a `purpose: cross-check` block (a native port of an already-judged idea) never change that idea's stage-1 verdict.

### A1 — NY 15-min opening-range breakout (MNQ, MES) — logged 2026-12-09, before testing
- **Rules:** opening range = 9:30–9:45 ET high/low. One stop-entry breakout per day, 9:45–11:30 ET. Stop at the opposite side of the range, target 2R, flat by 15:55 ET. 1 contract.
- **Costs:** $0.65/side per contract, 1 tick slippage.
- **Data:** in-sample only, 2021-07-16 → 2024-10-13 (TradingView Deep Backtesting, MNQ1! / MES1!, 5m).
- **Kill if:** < 200 trades, profit factor < 1.15 after costs, or one year carries the result.
- **Stage 1 result (Pine screen, MNQ1!, run 2026-12-09):** **KILLED by the pre-registered rule.** 833 trades, profit factor **1.141** (< 1.15), net +$9,914 on 1 contract, expectancy +$11.90/trade (bootstrap 95% CI −$2.21 to +$26.43, includes zero), 44.3% win rate, max drawdown $3,833 (intrabar). By year: 2021 (5.5 months) PF 1.54, +$3,886; 2022 PF 1.08; 2023 PF 1.06; 2024 PF 1.16 — the short 2021 stretch carries ~39% of the profit, 2022–23 are near breakeven. TradingView fills are optimistic (default 4-ticks-per-bar intrabar model), so the true edge is likely smaller. Not ported to the platform. Variants (other targets, ranges, windows) are new ideas and must be logged before testing. MES not run.

#### A1 native port (#37) — logged 2026-12-10, before any native run on real bars
- **Why port a killed idea:** it is the first strategy through the Eval Lab (building and testing the machinery).
- **The kill stands, whatever the native numbers say.** A native profit factor at or above 1.15 does not revive A1; a revival is logged here as a new test first.
- **The Pine screen did not run the logged rule exactly** (read from its trade list, the Pine source was not checked):
  - entry orders went live at **09:50 ET**, not 09:45 (no entry at 09:45; 551 of 833 trades entered on the 09:50 bar);
  - "flat by 15:55" filled at **16:00 ET** (all 207 flat exits);
  - stop = opposite side of the range, target = range edge ± 2 × range (measured from the trigger, not the fill). The port uses the same.
- **Native port:** the logged rule (09:45 and 15:55). A second, "TV-aligned" setting (09:50, 11:35, 16:00) exists only to compare with the screen.
- **Real bars:** in-sample only, 2R only. Other targets or sizes are run on synthetic bars only until logged here.
- **Result (2026-12-10, `docs/experiments/A1_native_validation.md`):** the port matches the screen (TV-aligned, outside roll weeks: 768 of 769 days, 100% same direction, every entry within 1 tick). The **logged rule** gives 821 trades, profit factor **1.104**, net +$7,231, weaker than the screen's 1.141. **Stays killed.**

#### A1 in the Eval Lab (#38) — logged 2026-12-14, before any A1 parity or job on real bars
- **Question:** does A1 pass the $50K Combine more often than random entries taken at the same moments, sized by the same rule, with the same costs? This is the Eval Lab's first real job.
- **The kill stands, whatever this shows.** Nothing here revives or retunes A1. A result that looks good is in-sample evidence only and would need a new logged test before any out-of-sample run.
- **Grid (80 configs, fixed now):** `docs/experiments/eval_lab_a1_mnq.json`. MNQ, data version 2. Risk per trade $250, 500, 750, 1000, 1500; target 1, 1.5, 2, 3 ranges; daily loss limit on and off; consistency 50% and 55%. Targets other than 2R and risk-based sizes have not been run on real bars before; this line is the logging the 2026-12-10 entry asks for.
- **Fixed:** A1's rules as logged (09:45 range, 11:30 window, stop at the other edge, flat by 15:55, one trade a day, no trade when the risk cannot buy one micro, cap 50 micros). In-sample only, 2021-07-16 → 2024-10-13. One 60-day attempt per trading day, 20 random-entry seeds, block bootstrap L = 60 (20 and 120 as sensitivity).
- **What the baseline isolates:** the random entry takes the same trigger bar, level, stop and target distances; only the side is a coin flip. So the gap measures the breakout's choice of direction, not its timing or its levels. It is following the breakout minus a coin flip between following and fading it, in pass rate: it can be positive because fading is bad, without A1 being profitable, or because good following days come in runs that coin flips break up.
- **Decision rule:** a config counts only if its gap's 95% CI (L = 60) is above zero **and** the gap is larger than every seed's best over all configs in the register. No config meeting it = "not detected in-sample", which does not show that A1 has no edge; the bar (the best seed's gap) and the CI widths are reported next to it, so it can be seen how large a gap could have been found. Also reported for the top configs, pass or fail: gap by year, neighbouring configs, fail split, and the L = 20 and 120 intervals, which cannot change the verdict. The headline is the largest gap with its CI and the best-of-N count, never the best raw pass rate.
- **Expectation:** no config meets the rule. A1's native profit factor on version 2 was 1.102 (2R, 1 contract, 834 trades), a small edge at best.
- **Known limits:** (1) these in-sample bars have already been looked at with A1 (Pine screen, native port, version 2 re-run), and those runs are not in the register count; (2) small risk sizes skip the wide-range days, so they trade a different set of days, not only a smaller size (skipped share reported per config); (3) with the daily loss limit on, a $1,500 risk, or $1,000 plus costs, can reach the $1,000 limit, which then ends the trade before the range stop; (4) the roughly 780 overlapping starts are only about 13 separate 60-day windows; (5) on the entry bar, price before the fill counts against A1's stop and can count for the fade's target, which tilts against A1; (6) one instrument, no higher-cost run, commissions are the placeholder values in `prop_rules.yaml`, and "pass rate" means passing within 60 trading days.
- **Order:** E2 regression, then parity (engine vs simulator, no result is read from it), then the job. MES is not run.
- **Result (2026-12-14, Eval Lab job `7a9281d93c4c`, simulator `32ccd49f5d0b`, in-sample only): an edge was not detected. This does not show that A1 has no edge. The kill stands.**
  - **Order of proof:** E2 regression 2,580 of 2,580 files identical to the published v1 digest; parity 1,260 attempts, 0 mismatches, every balance bit-identical; then the job. 779 attempt starts (2021-07-19 → 2024-07-22).
  - **Largest gap:** `r500_t1_dllon_c50` ($500 risk, 1R, daily limit on, consistency 50%) passes 26.2% of attempts, random entries 20.9%: **+5.3 points, 95% CI -9.2 to +25.3** (L = 20: -4.7 to +18.3; L = 120: -11.9 to +23.5).
  - **Best-of-N:** 80 configs, 53 distinct outcomes, 1 job. The bar (best gap any of the 20 random seeds reached over the same configs) is **+20.1 points**; 6 of the 20 seeds did at least +5.3 on their own best config.
  - **All configs:** gaps -3.5 to +5.3 points, median -0.6, 36 of 80 above zero. No CI is entirely above or below zero. CI widths 6 to 35 points (median 17), so a gap of about 10 points could easily have gone undetected.
  - **Highest raw pass rate** (not the headline): 32.7% (`r500_t3_dllon_c50`), random 31.4%.
  - **Skipped trades:** $250 risk cannot buy a micro on 82 of 834 signals (9.8%, about 5 to 6 per attempt) and mostly times out (84% of its largest-gap config's attempts); $500 skips 1 signal; $750 and up skip none.

| Config | Pass | Random | Gap | 95% CI (L = 60) | Gap 2021 / 22 / 23 / 24 | Fails on loss limit (random) |
|---|---|---|---|---|---|---|
| r500_t1_dllon_c50 | 26.2% | 20.9% | +5.3 | -9.2 to +25.3 | -15.5 / +10.3 / +0.8 / +21.7 | 70% (77%) |
| r500_t1.5_dllon_c50 | 28.6% | 23.5% | +5.1 | -10.2 to +17.6 | +23.2 / +7.0 / -7.4 / +9.2 | 70% (76%) |
| r500_t2_dllon_c50 | 31.8% | 27.5% | +4.4 | -10.5 to +16.0 | +18.2 / +5.8 / -8.4 / +13.5 | 67% (73%) |
| r250_t1_dllon_c50 | 5.5% | 1.9% | +3.6 | -2.5 to +15.2 | -1.7 / +15.7 / -2.8 / -2.1 | 11% (30%) |
| r1000_t1.5_dllon_c50 | 26.6% | 24.9% | +1.6 | -7.0 to +9.2 | +2.8 / +10.8 / -9.2 / +3.6 | 47% (51%) |

  - **Neighbours:** the gap does not hold across sizes: next to the best config, $750 risk gives -1.7 and $250 gives +3.6.

#### A1 on the native screen — logged 2026-12-21 (retrofit), before the native screen run
- **Why:** the first run of the native screen (`python -m propbt.eval_lab screen a1`), as a check of the machinery against what is already known about A1. It is a **cross-check, not a new test**: A1 was killed by the Pine screen (PF 1.141) and by its native port (PF 1.104 on version 1, 1.102 on version 2, 834 trades), and **stays killed** whatever this shows.
- **Retrofit:** A1 was logged and judged before the screen existed, so this block is added after the fact, and says so. The rules are the logged ones (09:45 range, 11:30 window, flat 15:55, 2R), 1 contract, in-sample, data version 2. Expectation, from the version 2 re-run (`docs/experiments/data_v2_rerun.md`): 834 trades, PF 1.102, so KILLED on profit factor.

```screen
id: A1
strategy: a1
purpose: cross-check
instruments: [MNQ]
data_version: 2
contracts: 1
kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
params_hash: a3ff70ecc8ca
note: retrofit - A1 was killed on 2026-12-09; this checks the screen against the known native result
```

#### A1 native screen — MNQ — 2026-12-21 (cross-check)
- **Run:** the native engine, 1 contract, data version 2, in-sample only (2021-07-16 to 2024-10-11), loss limits and target off (not a Combine), the engine's costs. Strategy hash `a3ff70ecc8ca` (the block's), block committed at `8efd9b2`.
- **Verdict by the rules in the block** (at least 200 trades, profit factor at least 1.15, no year over 50% of net profit): **KILLED**: profit factor 1.102 is below 1.15.
- **Purpose is cross-check:** this does not change A1's stage-1 verdict; it tests the screen against the earlier result.
- **Numbers:** 834 trades, profit factor **1.102**, net $7,186, win rate 42.2%, average win $221 / average loss -$146, expectancy $9 per trade (bootstrap 95% CI -$6 to $23), max closed-trade drawdown $3,471.
- **Best year:** 2022, 36.5% of net profit.

| Year | Trades | Net | PF | Win rate |
|---|---|---|---|---|
| 2021 | 118 | $2,287 | 1.297 | 49.2% |
| 2022 | 258 | $2,622 | 1.091 | 43.0% |
| 2023 | 257 | $772 | 1.043 | 38.5% |
| 2024 | 201 | $1,505 | 1.092 | 41.8% |


### A2 — Overnight high/low sweep and reclaim (MNQ, MES) — logged 2026-12-18, before testing
- **Idea:** at the New York open, price often runs the overnight high or low (stops resting there) and then snaps back. Fade the failed breakout.
- **Rules:** overnight range = high/low from 18:00 ET (previous day) to 09:30 ET. Entry window 09:30–11:00 ET, 5-minute bars, decisions on bar close.
  - Short: price trades above the overnight high (the sweep), then a bar closes back below it (the reclaim) → short at the next bar's open. Stop 1 tick above the highest price of the sweep. Target = R × risk.
  - Long: the mirror at the overnight low.
  - Only the first reclaim per side is considered; skip it if the risk is under 1 point. One trade per day. Flat by 15:55 ET.
- **Parameters fixed for the screen:** target 2R, 1 contract.
- **Costs:** $0.65/side per contract, 1 tick slippage.
- **Data:** in-sample only, 2021-07-16 → 2024-10-13 (TradingView Deep Backtesting, MNQ1! / MES1!, 5m).
- **Kill if:** < 200 trades, profit factor < 1.15 after costs, or one year carries the result.
- **Stage 1 result (Pine screen, MNQ1!, run 2026-12-18):** **KILLED by the pre-registered rule.** 595 trades, profit factor **1.067** (< 1.15), net +$1,937 on 1 contract, expectancy +$3.25/trade (bootstrap 95% CI −$6.85 to +$13.81, includes zero), 34.1% win rate, average win/loss 2.06, max drawdown $3,276 (intrabar). By year: 2021 PF 1.29, 2022 1.11, 2023 0.92 (−$661), 2024 1.08. Shorts PF 1.18 vs longs 0.96 — noted, but a shorts-only version would be a new idea found by looking at this result (data snooping) and must be logged and counted as such. MES not run.

#### A2 calibration of the Pine-screen kill rule — logged 2026-12-18, before parity and the job
- **Not a new idea.** A2 is dead by its pre-registered rule and stays dead whatever this shows. The question is whether the Eval Lab's pass-rate test agrees with a kill made on profit factor.
- **Input:** the screen's trade list, `data/tv_A2_MNQ.xlsx` (Europe/Dublin, 5m, level fill mode, data version 2), import `9f72ac6c2bd9`. Accepted: 595 trades, 586 matched, 9 unmatched (1.5% of trades, 1.6% of absolute P&L), 99.1% within 5 points outside roll weeks, median difference 0.
- **Grid (20 configs):** `docs/experiments/eval_lab_a2_mnq_calibration.json`. 1–5 MNQ contracts, daily loss limit on and off, consistency 50% and 55%, 20 random-entry seeds, in-sample only. Evidence rule as for A1.
- **Concern found by reading the code, before any run:** a level-mode import keeps only the exit that happened (stop, target or time), and the random side gets just that one leg. A flipped stop-out has no target and a flipped winner has no stop, so the random side's bracket depends on how the real trade ended. This should push the random side down and the gap up.
- **Test of the concern (diagnostic, not the headline):** the same simulator, seeds and configs, with every trade carrying A2's full bracket (stop at the sweep, target 2R, the screen's flat time) for both sides. The strategy's own attempts must come out identical to the job's.
- **Result (2026-12-21, Eval Lab job `d0aee452b20d`, simulator `718726f63ffa`, in-sample only): an edge was not detected. This agrees with the Pine screen's kill, but only weakly. A2 stays dead.**
  - **Order of proof:** parity 1,260 attempts, 0 mismatches, every balance bit-identical (resumed after an interrupted run); then the job. 779 attempt starts (2021-07-19 → 2024-07-22), 586 matched signals, none skipped. One local worker at a time during parity (about 0.5 GB each, 0.8 GB free); the job ran in 20 seconds.
  - **Largest gap:** `n4_m1_psnone_dlloff_c50` (4 MNQ, daily limit off, consistency 50%) passes 24.1% of attempts, random entries 16.0%: **+8.2 points, 95% CI -5.5 to +25.8** (L = 20: -2.8 to +20.8; L = 120: -7.9 to +31.0).
  - **Best-of-N:** 20 configs, 18 distinct outcomes (the two 1-contract consistency-55% configs repeat their 50% twins), 1 job. The bar (best gap any of the 20 random seeds reached over the same configs) is **+15.4 points**; 7 of the 20 seeds did at least +8.2 on their own best config. The gap is under the bar and the CI includes zero: no config meets the evidence rule.
  - **All configs:** gaps -0.6 to +8.2, median +4.5, 16 of 20 above zero. Only the 1-contract configs have a CI entirely on one side of zero, and it is below zero (-1.3 to -0.1): 1 contract passes 0% of attempts against 0.6% for random (probably too small to reach the profit target in 60 days; not checked). CI widths for the other 16 are 24 to 31 points, so a gap of about 15 points could have gone undetected.
  - **Highest raw pass rate** (not the headline): 24.3% (`n4_m1_psnone_dlloff_c55`), random 16.7%.

| Config | Pass | Random | Gap | 95% CI (L = 60) | Gap 2021 / 22 / 23 / 24 | Fails on loss limit (random) |
|---|---|---|---|---|---|---|
| n4_m1_psnone_dlloff_c50 | 24.1% | 16.0% | +8.2 | -5.5 to +25.8 | +8.1 / +28.7 / -3.8 / -7.2 | 69% (82%) |
| n4_m1_psnone_dlloff_c55 | 24.3% | 16.7% | +7.5 | -6.0 to +25.1 | +7.9 / +27.7 / -4.4 / -7.5 | 69% (82%) |
| n4_m1_psnone_dllon_c50 | 23.7% | 17.0% | +6.7 | -6.3 to +23.8 | +7.5 / +26.9 / -6.9 / -5.5 | 66% (21%) |
| n3_m1_psnone_dlloff_c50 | 20.4% | 14.0% | +6.5 | -7.1 to +24.0 | +12.6 / +25.6 / -2.9 / -16.1 | 58% (81%) |
| n5_m1_psnone_dllon_c50 | 22.8% | 16.7% | +6.1 | -5.5 to +21.6 | -0.0 / +22.7 / -5.6 / +2.5 | 65% (20%) |

  - **Year pattern:** 2022 carries the whole gap (+23 to +29 points); 2023 is negative in all 5 configs shown and 2024 in 4 of 5, the same shape as the screen's 2023 loss (PF 0.92). This is the "one year carries the result" kill, seen from the pass-rate side.
  - **Neighbours:** the gap rises with size and then falls (4 contracts +8.2, 3 contracts +6.5, 5 contracts +5.5, 2 contracts +1.2), a smooth hump rather than a spike, but all of it inside the CIs.
  - **Does it agree with the kill?** On the decision, yes: both say "not shown to work", and neither revives A2. As a second opinion it is weak. The Eval Lab did not contradict the screen, but with CIs about 27 points wide it could not have caught a modest edge either, and its point estimates are positive (median +4.5) for a strategy whose screen was PF 1.067 with a CI on expectancy that includes zero. Those two facts fit either a thin real edge or the bias below. They do not separate the two.
  - **The concern logged above is not tested.** The diagnostic (full A2 bracket on both sides) needs code the Eval Lab does not have, so it was not run. The direction of the bias is as predicted (random side too weak, gap too large), so the positive gaps should be read as an upper bound. No conclusion is drawn about how much.
  - **Calibration verdict, one data point:** a PF < 1.15 kill and a no-evidence Eval Lab result agreed on A2. They also agreed on A1. Neither run shows what the Eval Lab would say about a strategy the screen passes, so this does not show that the screen's kill rule is too strict or too loose.

#### A2 native port — logged 2026-12-21, before any native run on real bars
- **Why port a killed idea:** to see whether the platform's screen, run natively on our bars and costs, reproduces TradingView's (PF 1.067). It is a cross-check of the screen machinery, **not a new test**. **A2 stays killed by the Pine screen whatever the native numbers say**; a native PF at or above 1.15 does not revive it (a revival would be logged here as a new test first).
- **What was read to fix the port's rules:** only the screen's trade list (`data/tv_A2_MNQ.xlsx`, import `9f72ac6c2bd9`, already looked at) and our 1-minute bars to rebuild the overnight range, to see what Pine did where the logged rule is silent. No native strategy has been run. Roll weeks (55 of the 595 trades) are left out of these checks because the two price series differ there.
- **What the 540 non-roll-week trades show:**
  - Every one reproduces the logged geometry on our bars: a 5-minute bar trades through the overnight extreme, and the reclaim bar closes back inside. The overnight range runs from 18:00 ET on the previous *calendar* day (Sunday 18:00 for Mondays) to 09:30 ET.
  - The sweep and the reclaim can be the **same bar**: 158 of the 540 entries are on the 09:35 bar, so the 09:30–09:35 bar both swept and reclaimed. The last entry bar is 11:00, so "window 09:30–11:00" means the reclaim bar closes by 11:00.
  - **Stop** = the sweep's extreme ± 1 tick, the sweep running from its first bar **through the reclaim bar inclusive**. Losing trades exit within 0.25 points of that level in 99.4% of 341 cases (median one tick worse, the stop's 1 tick of slippage).
  - **Target** = 2 × (reclaim bar's **close** to the stop), measured from that close, **not from the fill**. All 168 target exits sit at 2.00 R on that basis (within 0.05), against 75.6% on a fill basis. The fill is the next bar's open, a median 0 and on average 0.38 points (absolute) from the close.
  - **Flat:** all 32 flat exits fill at 16:00 ET (labelled "flat by 15:55"), as in A1.
  - No trade in the list has a stop-to-close distance under 1.75 points, so the "skip if risk < 1 point" rule never bound there and cannot be checked against the list.
- **Native port rules (fixed now):**
  1. 5-minute bars built from the 1-minute bars; decisions only on a completed 5-minute bar; entry is a market order filled at the next bar's open.
  2. Overnight range from 1-minute bars, 18:00 ET previous calendar day to 09:30 ET. No bar in that range, or a range of zero width: no trade that day.
  3. Short: a bar with high above the overnight high is the sweep; the first bar (the sweep bar itself, or a later one) that closes back below it is the reclaim, if its close is by 11:00 ET. Long: the mirror. Only the first reclaim per side is considered, whether or not it is taken.
  4. Stop: sweep extreme ± 1 tick, as above. Risk = |reclaim close − stop|, skipped if under 1 point. Target = reclaim close ∓ 2 × risk, in price levels, on the tick grid, the farther tick when between ticks (A1's rule).
  5. One trade a day: the first reclaim in time order takes the day. If one bar reclaims both sides, no trade that day (not observable in the list; the number of such days is reported).
  6. Flat by 15:55 ET through the engine's holding rule (early-close days flatten at the day's last bar). A second, "TV-aligned" setting flats at 16:00 and exists only for the comparison, as for A1.
  7. Costs as everywhere: $0.65/side, 1 tick slippage on stop and market fills, 1 contract, limits off (not a Combine).
- **Comparison bar, fixed now** (A1's): outside roll weeks, on days both traded, at least 95% the same direction and a median entry difference of at most 1 tick. Also reported, with no bar: same exit reason, exit within a tick, trades / net / PF by year for both, and everything inside roll weeks. Differences are reported, **not closed**: nothing is tuned toward the screen's 1.067.
- **Not done here:** a native A2 sweep in the Eval Lab. The logged concern about the import's one-sided bracket stays untested.

#### A2 on the native screen — logged 2026-12-21, before the native screen run
- **What this runs:** `python -m propbt.eval_lab screen a2 --instrument MNQ`: the native port as fixed in "A2 native port" above, 1 contract, in-sample, data version 2, loss limits off, the engine's costs. The comparison with the TradingView list (`python -m propbt.research.a2_tv_compare`) is run with it.
- **Cross-check, not a new test.** A2 is killed by the Pine screen. A native PF at or above 1.15 would not revive it. MES is not run.
- **Expectation, written before the run:** a profit factor within about 0.1 of the screen's 1.067, below 1.15, so KILLED on profit factor. If the native number is far from that, the cause is looked for (data, fills, the port's open points) before anything is concluded.

```screen
id: A2
strategy: a2
purpose: cross-check
instruments: [MNQ]
data_version: 2
contracts: 1
kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
params_hash: edbf7b6715f0
note: native port of the A2 Pine screen, to compare the platform's screen with TradingView's (PF 1.067)
```

#### A2 native screen — MNQ — 2026-12-21 (cross-check)
- **Run:** the native engine, 1 contract, data version 2, in-sample only (2021-07-16 to 2024-10-11), loss limits and target off (not a Combine), the engine's costs. Strategy hash `edbf7b6715f0` (the block's), block committed at `8efd9b2`.
- **Verdict by the rules in the block** (at least 200 trades, profit factor at least 1.15, no year over 50% of net profit): **KILLED**: profit factor 1.068 is below 1.15; 2022 carries 70.7% of the net profit, more than 50%.
- **Purpose is cross-check:** this does not change A2's stage-1 verdict; it tests the screen against the earlier result.
- **Numbers:** 595 trades, profit factor **1.068**, net $1,943, win rate 34.3%, average win $150 / average loss -$73, expectancy $3 per trade (bootstrap 95% CI -$7 to $13), max closed-trade drawdown $2,974.
- **Best year:** 2022, 70.7% of net profit.

| Year | Trades | Net | PF | Win rate |
|---|---|---|---|---|
| 2021 | 85 | $888 | 1.283 | 37.6% |
| 2022 | 181 | $1,374 | 1.136 | 34.3% |
| 2023 | 188 | -$844 | 0.902 | 30.9% |
| 2024 | 141 | $525 | 1.078 | 36.9% |


#### A2 native cross-check vs TradingView — 2026-12-21 (`docs/experiments/A2_native_validation.md`)
- **The native screen reproduces TradingView's:** 595 trades each, profit factor **1.068 vs 1.067**, net $1,943 vs $1,936, and the same sign in every year (2023 is the losing year in both: PF 0.902 native, 0.923 TradingView). The expectation logged beforehand (within about 0.1 of 1.067, below 1.15) held.
- **Day by day** (flat at 16:00 as the screen did): 595 of 595 days traded by both, 100% the same direction, entry within a tick on 100% outside roll weeks (94.5% inside), same exit reason 99.3%. The comparison bar fixed in advance is met. 15 days differ; one early-close day (2022-11-25) is $97.50 of the $105 net gap, and the rest are small or in roll weeks. Five days with a different stop/target outcome are not traced.
- **Read it as:** the platform's screen, run natively, agrees with a Pine screen on a rule whose open points were read from that screen's list, so the agreement on stop and target levels is by construction; the agreement on *which days trade and on which side* is the real check of the machinery.
- **A2 stays killed.** The native screen also kills it on the logged rules (PF 1.068 < 1.15) and, by the best-year rule added on 2026-12-21, because 2022 carries 70.7% of the net profit (60.3% on the TradingView list). The screen's own verdict for an idea with `purpose: cross-check` changes nothing about A2's stage-1 verdict.

### A3 to A5: the rules they share — logged 2026-12-22, before any run on real bars

- **Common to A3, A4 and A5 (fixed now):**
  - 5-minute bars built from the 1-minute bars, aligned to the clock (09:30, 09:35, ...). A decision is made when a bar's last 1-minute bar arrives and reads nothing later; the order is a market order filled at the next bar's open. A window "from X to Y" holds a 5-minute bar if it starts at or after X and ends by Y, and the whole pattern (not only its last bar) must lie inside it.
  - **Stop and target are price levels set at the decision, and the target is measured from the decision bar's close, not from the fill** (the fill is not known at the decision; A2's port found the TradingView screen measured it this way). Risk = |decision close - stop|; a setup whose risk is under 1 point is skipped. A skipped setup is used up (its side, or for A3 the day's direction) and is not replaced by a later one; the other side stays open.
  - One trade per day, the first setup in time order. Flat by 15:55 ET through the engine's holding rule (an early-close day flattens at its last bar). Target prices go to the farther tick, as for A1 and A2.
  - Loss limits and profit target off (not a Combine), as in the A1 and A2 screens. In-sample only (2021-07-16 to 2024-10-13), data version 2, MNQ; MES is not run.

### A3 — Trend-day pullback (MNQ) — logged 2026-12-22, before any run on real bars
- **Idea:** when the first hour moves far (relative to a normal day), the day tends to keep its direction; buy the first dip to a short-term average on a trend day, sell the first rally on a down day.
- **Rules:**
  - **Trend day:** at 10:30 ET the move is the close of the 5-minute bar ending 10:30 minus the open of the 09:30 bar. If |move| ≥ 0.5 × the average daily range of the previous 14 completed sessions, the day's direction is the sign of the move; otherwise no trade. Average daily range = the mean of (high - low) of the regular session (09:30-16:00 ET) over the 14 most recent earlier days the data has; fewer than 14 earlier days: no trade. Early-close and holiday sessions count as they are. Today is never in the average.
  - **Entry:** from 10:30 to 14:00 (the pullback bar starts at or after 10:30 and ends by 14:00): with the trend up, the first 5-minute bar whose low is at or below the 20-bar EMA and that closes above it (strictly) goes long at the next bar's open. Mirror for a down day: high at or above the EMA, close below it.
  - **EMA:** of the 5-minute closes, weight 2/21, over every 5-minute bar in the data (overnight included, continuous across days), seeded with the first close and not used before 20 bars; the value at a bar includes that bar's own close.
  - **Stop:** that bar's low - 1 tick (high + 1 tick for a short). **Target:** 2R from the bar's close.
- **Costs:** $0.65/side per contract and 1 tick slippage (the engine's, as for A1 and A2), 1 contract.
- **Data:** in-sample only, 2021-07-16 → 2024-10-13, data version 2 (volume-rolled), MNQ, 5-minute bars from the 1-minute bars.
- **Kill if:** < 200 trades, profit factor < 1.15 after costs, or the best calendar year's net P&L is more than 50% of the total net profit (the rules of the "Strategy funnel" section, as for every idea so far).
- **Parameters fixed for the screen:** 0.5 × ADR, 14 sessions, EMA 20, 2R, 1 tick. None is tuned; they were given with the idea.
- **Expectation, written before the run:** most intraday trend-following filters on index futures are near flat after costs; I expect a profit factor between 1.0 and 1.15 and a kill. The trend filter leaves only some days, so the 200-trade rule could bind.
- **Known limits:** (1) it is a Stage 1 screen at 1 contract: a survivor is only allowed into the Eval Lab, it is not an edge; (2) A3, A4 and A5 are screened in one queue on the same in-sample bars, so the chance that at least one of three passes by luck is higher than for one idea alone; (3) the native screen runs the engine's fills (stop and target inside the bar, 1 tick of slippage on stops and market orders), not TradingView's; (4) no chain grid is logged, so a survivor is **not** chained into the Eval Lab by `--chain`: that needs a logged grid and an Eval Lab strategy first.

```screen
id: A3
strategy: a3
purpose: screen
instruments: [MNQ]
data_version: 2
contracts: 1
kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
params_hash: 71cab9df71b9
note: trend-day pullback, move 09:30-10:30 vs 0.5 x 14-session ADR, first 5m pullback to the 20-bar EMA, 2R
```

#### A3 native screen — MNQ — 2026-12-22
- **Run:** the native engine, 1 contract, data version 2, in-sample only (2021-08-19 to 2024-10-04), loss limits and target off (not a Combine), the engine's costs. Strategy hash `71cab9df71b9` (the block's), block committed at `0a95330`.
- **Verdict by the rules in the block** (at least 200 trades, profit factor at least 1.15, no year over 50% of net profit): **KILLED**: 118 trades, fewer than 200; profit factor 0.823 is below 1.15.
- **A3 is killed by its pre-registered rule.**
- **Numbers:** 118 trades, profit factor **0.823**, net -$553, win rate 36.4%, average win $60 / average loss -$42, expectancy -$5 per trade (bootstrap 95% CI -$15 to $6), max closed-trade drawdown $864.
- **Best year:** 2021, net profit is not positive.

| Year | Trades | Net | PF | Win rate |
|---|---|---|---|---|
| 2021 | 20 | $308 | 2.249 | 50.0% |
| 2022 | 32 | -$486 | 0.542 | 34.4% |
| 2023 | 38 | $48 | 1.059 | 36.8% |
| 2024 | 28 | -$422 | 0.578 | 28.6% |

### A4 — VWAP stretch reversion (MNQ) — logged 2026-12-22, before any run on real bars
- **Idea:** price that has stretched two volume-weighted standard deviations from the session VWAP tends to snap back toward it; fade the first bar that closes back inside the band.
- **Rules:**
  - **VWAP and sigma:** from the 09:30 bar of each day, on 5-minute bars, price p = (high + low + close) / 3 of the bar and weight = the bar's volume. vwap = Σ(p v) / Σ v; sigma = sqrt(max(Σ(p² v) / Σ v - vwap², 0)) (population). Each bar's values include that bar. Overnight bars are not in it.
  - **Excursion:** from 10:00 to 15:00 (the excursion's first bar starts at or after 10:00 and the bar that ends it ends by 15:00): a bar that closes above vwap + 2 sigma starts an upper excursion; the first later bar that closes at or below that band ends it and goes short at the next bar's open, fading toward VWAP. Lower side: the mirror (close below vwap - 2 sigma, then the first bar that closes at or above it, long). Only the first excursion per side is considered, taken or skipped. A bar that closes beyond the band while an excursion is open just extends it.
  - **Stop:** the highest high (lowest low) of the bars from the excursion's first bar through the bar that ends it, inclusive, + 1 tick (- 1 tick for a long). Risk = |close of the ending bar - stop|, skipped under 1 point.
  - **Target:** the VWAP value at the ending bar (a fixed level, taken to the farther tick from that bar's close). Skipped if it is under 1R (1 × the risk) away from the close, or on the wrong side of it (the ending bar closed past the VWAP).
- **Costs:** $0.65/side per contract and 1 tick slippage (the engine's, as for A1 and A2), 1 contract.
- **Data:** in-sample only, 2021-07-16 → 2024-10-13, data version 2 (volume-rolled), MNQ, 5-minute bars from the 1-minute bars.
- **Kill if:** < 200 trades, profit factor < 1.15 after costs, or the best calendar year's net P&L is more than 50% of the total net profit (the rules of the "Strategy funnel" section, as for every idea so far).
- **Parameters fixed for the screen:** 2 sigma, 10:00-15:00, 1R minimum reward, 1 tick. None is tuned.
- **Expectation, written before the run:** mean reversion to VWAP is the best-known intraday idea and so the most crowded; with the 1R floor and costs I expect a profit factor near 1.0, a win rate above 55% with average losses larger than average wins, and a kill. If a noisy sigma on thin sessions matters, that is read from the results; nothing is adjusted in advance.
- **Known limits:** (1) it is a Stage 1 screen at 1 contract: a survivor is only allowed into the Eval Lab, it is not an edge; (2) A3, A4 and A5 are screened in one queue on the same in-sample bars, so the chance that at least one of three passes by luck is higher than for one idea alone; (3) the native screen runs the engine's fills (stop and target inside the bar, 1 tick of slippage on stops and market orders), not TradingView's; (4) no chain grid is logged, so a survivor is **not** chained into the Eval Lab by `--chain`: that needs a logged grid and an Eval Lab strategy first.

```screen
id: A4
strategy: a4
purpose: screen
instruments: [MNQ]
data_version: 2
contracts: 1
kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
params_hash: 8f29778dea09
note: VWAP stretch reversion, first 5m close back inside VWAP +/- 2 sigma, fade to the VWAP level, stop at the excursion extreme
```

#### A4 native screen — MNQ — 2026-12-22
- **Run:** the native engine, 1 contract, data version 2, in-sample only (2021-07-16 to 2024-10-11), loss limits and target off (not a Combine), the engine's costs. Strategy hash `8f29778dea09` (the block's), block committed at `0a95330`.
- **Verdict by the rules in the block** (at least 200 trades, profit factor at least 1.15, no year over 50% of net profit): **KILLED**: profit factor 0.848 is below 1.15.
- **A4 is killed by its pre-registered rule.**
- **Numbers:** 621 trades, profit factor **0.848**, net -$2,950, win rate 26.7%, average win $99 / average loss -$43, expectancy -$5 per trade (bootstrap 95% CI -$10 to $1), max closed-trade drawdown $5,521.
- **Best year:** 2024, net profit is not positive.

| Year | Trades | Net | PF | Win rate |
|---|---|---|---|---|
| 2021 | 84 | -$1,767 | 0.344 | 17.9% |
| 2022 | 196 | -$3,072 | 0.622 | 23.0% |
| 2023 | 194 | $145 | 1.030 | 29.9% |
| 2024 | 147 | $1,744 | 1.457 | 32.7% |

### A5 — Prior-day level break and retest (MNQ) — logged 2026-12-22, before any run on real bars
- **Idea:** yesterday's high and low are widely watched; when price breaks one and comes back to test it from the other side, the level acts as support (or resistance), so trade the retest in the direction of the break.
- **Rules:**
  - **Levels:** the high and low of the previous regular session (09:30-16:00 ET), the latest earlier day the data has (Monday uses Friday). Overnight is not part of them. **No trade on a day when the contract changed between that session and today's open** (data version 2 prices are not adjusted, so the levels would belong to the old contract); those days are counted and reported.
  - **Break:** from 09:45 to 13:00 (the break bar, like every bar of the pattern, starts at or after 09:45 and ends by 13:00; a close above the level before 09:45 does not count): a 5-minute bar that closes above the prior-day high is a break. Once broken, the level stays broken for the day.
  - **Retest:** the first LATER bar (not the break bar itself) whose low is at or below the level + 1 tick and that closes above the level goes long at the next bar's open. Mirror for the prior-day low: a bar that closes below it is the break; the first later bar whose high is at or above the level - 1 tick and that closes below the level goes short.
  - **Stop:** the retest bar's low - 1 tick (high + 1 tick for a short). **Target:** 2R from the retest bar's close. The first retest per side is the only one considered, taken or skipped.
- **Costs:** $0.65/side per contract and 1 tick slippage (the engine's, as for A1 and A2), 1 contract.
- **Data:** in-sample only, 2021-07-16 → 2024-10-13, data version 2 (volume-rolled), MNQ, 5-minute bars from the 1-minute bars.
- **Kill if:** < 200 trades, profit factor < 1.15 after costs, or the best calendar year's net P&L is more than 50% of the total net profit (the rules of the "Strategy funnel" section, as for every idea so far).
- **Parameters fixed for the screen:** 09:45-13:00, within 1 tick, 2R, 1 tick. None is tuned. The "whole pattern inside the window" reading is a choice: the other reading (only the retest bar must be in the window) would also count breaks before 09:45; it is a different test and would be logged first.
- **Expectation, written before the run:** price-level reactions are noisy; it needs a break and then a retest inside a 3 hour window, so the 200-trade rule could bind; I expect a profit factor of 1.0 to 1.1 and a kill.
- **Known limits:** (1) it is a Stage 1 screen at 1 contract: a survivor is only allowed into the Eval Lab, it is not an edge; (2) A3, A4 and A5 are screened in one queue on the same in-sample bars, so the chance that at least one of three passes by luck is higher than for one idea alone; (3) the native screen runs the engine's fills (stop and target inside the bar, 1 tick of slippage on stops and market orders), not TradingView's; (4) no chain grid is logged, so a survivor is **not** chained into the Eval Lab by `--chain`: that needs a logged grid and an Eval Lab strategy first.

```screen
id: A5
strategy: a5
purpose: screen
instruments: [MNQ]
data_version: 2
contracts: 1
kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
params_hash: e7e3fd15efec
note: prior-day high/low break and retest, close beyond the level, first later bar within 1 tick that closes back beyond it, 2R
```

#### A5 native screen — MNQ — 2026-12-22
- **Run:** the native engine, 1 contract, data version 2, in-sample only (2021-07-20 to 2024-10-09), loss limits and target off (not a Combine), the engine's costs. Strategy hash `e7e3fd15efec` (the block's), block committed at `0a95330`.
- **Verdict by the rules in the block** (at least 200 trades, profit factor at least 1.15, no year over 50% of net profit): **KILLED**: profit factor 0.847 is below 1.15.
- **A5 is killed by its pre-registered rule.**
- **Numbers:** 395 trades, profit factor **0.847**, net -$2,025, win rate 33.2%, average win $85 / average loss -$50, expectancy -$5 per trade (bootstrap 95% CI -$13 to $3), max closed-trade drawdown $3,500.
- **Best year:** 2021, net profit is not positive.

| Year | Trades | Net | PF | Win rate |
|---|---|---|---|---|
| 2021 | 56 | $787 | 1.647 | 48.2% |
| 2022 | 118 | -$1,412 | 0.717 | 30.5% |
| 2023 | 119 | -$313 | 0.902 | 32.8% |
| 2024 | 102 | -$1,087 | 0.715 | 28.4% |

## How to fill a row (daily loop)

1. Edit `propbt/config/strategy.yaml` — one change.
2. Run `python run.py evaluate --config propbt/config/strategy.yaml` → note the `run_id`.
3. Open the run in the viewer; read the OOS stats (V3 in-sample/OOS toggle).
4. Append a row here. Commit the config + this file together.
5. If REVERT: `git revert`/restore the config, keep the log row (the failed attempt is data).

## Standing reminders

- Before changing SL points, check the **MAE/MFE scatter** and a few trades in **replay** — confirm the stop is actually clipping winners, don't guess.
- A config that only wins at one exact parameter value is fragile. Prefer settings that stay good across small neighbors.
- Re-verify Topstep rules periodically; if they change, update `CLAUDE.md` + `prop_rules.py`, and note it here.
