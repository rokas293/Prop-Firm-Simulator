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
