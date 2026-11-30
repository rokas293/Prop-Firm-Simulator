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
