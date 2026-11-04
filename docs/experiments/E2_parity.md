# E2 parity: fast simulator vs the real engine

**Result: the fast simulator matched the real engine on all 1,260 attempts, with no mismatches.** Every final balance was
bit-identical, so the $0.000001 tolerance was never used. This was measured before any grid run. It does not say anything
about whether the strategy works.

"Match" is defined in `E2_prereg.md` section 8: identical verdict, fail reason, end time, day-log count, fill counts by type
and broker rejections, plus final balance within $0.000001. The engine side is the real broker, portfolio, tracker and
stepper, running the real strategy legs through `PassLabPolicy`.

## Results

| Stage | Attempts | Horizon | Mismatches | Not bit-identical | Rejections | Engine time |
|---|---:|---|---:|---:|---:|---:|
| 1: 12 cases × 10 starts | 120 | 60 days | 0 | 0 | 0 | 396 s |
| Targeted: 12 cases × 55 starts around rare calendar events | 660 | 5 days | 0 | 0 | 0 | 919 s |
| 2: 12 cases × the other 40 starts | 480 | 60 days | 0 | 0 | 0 | 3,532 s |
| **Total** | **1,260** | | **0** | **0** | **0** | **81 min** |

The targeted stage's 55 starts per case are 3 phantom Sundays, 48 early closes, 3 spring DST changes and the last start date.

**Signal cache, tested on its own:** the real legs, with no policy or simulator, over the first 2 trading days from every 5th
start date. That is 312 checks and 5,279 signals, with 0 differences. The monthly-chunked cache also equals an unchunked run
over September to October 2021 (MNQ 310 signals, MES 474).

Stage 1 was allowed to stop the work, as requested. It was clean, so stages 2 and targeted went ahead.

## Event coverage

The prereg requires each event below to occur at least once, or to be covered by a synthetic test against the real engine.
All of them occurred in the real-data sample except the 1-lot floor, which this grid cannot reach.

| Required event | Count in the 1,260 attempts | Notes |
|---|---:|---|
| DLL lock with a position open | 120 | |
| MLL breach at a crossing price | 629 | |
| Target hit, then a later consistency pass | 35 | |
| Timeout at the 60-day horizon | **1** | **Thin.** Case 6, start 2022-02-04. Also covered by a synthetic test against the real engine. See the limits below |
| Attempt unresolved at its horizon, any length | 232 | 231 of these are the targeted stage's 5-day horizon, on the same code path |
| Cap-bound sizing | 753 entries | MNQ only: cases 2 (640), 5 (109) and 1 (4). MES never reaches 50 on this grid |
| Null flips, continuation leg | 3,218 flips of 6,495 signals | Signals available inside the windows of the four null cases |
| Null flips, mean-reversion leg | 5,936 flips of 11,902 signals | Same. Available, not necessarily taken: see the limits below |
| Same-bar entry and exit | 294 | |
| Flat-by flatten | 57 | |
| Trade on a phantom night | 38 | Another 18 attempts crossed one alive without trading it |
| Gap-day flatten | 154 | 128 from the targeted stage, 26 of the 600 60-day attempts |
| 1-lot floor overshoot | **0** | The smallest size on this grid is 5 contracts. Unit-tested in `tests/test_pass_lab_policy.py` |
| Broker rejection | 0 | Expected, since the policy never sends a refusable order |

Fills compared: 9,331 entries, 5,121 stops, 3,179 targets, 155 daily-lock flattens, 629 MLL flattens, 247 session-close
flattens.

## Known engine issues: replicated, not fixed

The simulator reproduces both so that it matches the engine. Neither is fixed in E2. Each gets a separate engine fix later,
with golden accounting. The number of grid attempts each one touches is reported in `E2_results.md`, once the grid has run.

**1. Gap-day stale balance.** When the flat-by time falls in a data gap (an early close), the engine applies the flatten on
the first bar after the gap. If that bar opens a new trading day, the tracker closes the old day with its stale
`_last_balance`, so the flatten's P&L lands on the new day. The old day's end-of-day balance omits it, which affects the
MLL's trailing stamp, the daily P&L and the consistency count.

`test_known_issue_gap_day_flatten_lands_on_the_next_day_in_both` demonstrates this on the real engine. A long position is
held into a 2023-11-15 early close, with the last bar before the gap marked 5 points down:
- The 11-15 day log ends at exactly $50,000, with no flatten in it.
- The next day's log has the loss.
- The attempt's final balance is below $50,000.
- The simulator agrees on all of it.

**2. Phantom fall-back Sunday.** `add_trading_day` adds 24 absolute hours to a tz-aware midnight. On a fall-back Sunday, the
bars from 18:00 to 23:59 ET are therefore labelled as a trading day that does not exist. In-sample that is 2021-11-07,
2022-11-06 and 2023-11-05. The night is split in two: the DLL, the EOD stamp and the trade slots reset at midnight, and the
Asia signal can fire twice.

`test_known_issue_phantom_sunday_splits_the_night_in_both` shows a max-1-trade config taking two trades on that night, on the
engine and the simulator alike.

## Stressed terms (`E2_prereg.md` Amendment 2 item 3)

Run on 2026-11-04 from the tagged commit `e2-pre-grid`, so on exactly the code the grid uses: slippage of 2 ticks and commission of
$1.80 per contract round turn, on `PARITY_CASES` 1, 2, 7 and 8 (A and null on each instrument).

| Round | Starts per case | Horizon | Attempts so far | Mismatches | Not bit-identical |
|---|---:|---:|---:|---:|---:|
| 1 | 3 | 5 days | 12 | 0 | 0 |
| 2 | 6 | 10 days | 36 | 0 | 0 |

The first round reached no flat-by flatten, so the sample grew once; the cap is 3 growths. Fills over the 36 attempts: 114 entries,
58 stops, 34 take-profits, 2 flat-by flattens and 20 MLL flattens. Every required type was reached.

**Limits.** A daily-lock flatten was not reached here, though the amendment did not require it. That path differs from the others only
in the cost values it subtracts. These 4 cases do not cover the Top-10 configs the stress runs will use, which are not known yet.
Pass and fail counts for this stage were not printed or read; only fills and mismatches were.

## What was not tested

- **Parity covers 12 of the 1,280 configs.** They were chosen to span the dimensions and every risk and target, but the other
  configs are matched by extension, not by test. A bug that only appears at an untested combination would not show here.
- **Only 4 of the 12 cases are null runs, one seed each.** Other seeds differ only by direction, through a function tested
  against the policy's own (`test_vector_null_flips_equal_the_policys`).
- **Only 1 of the 600 60-day attempts timed out.** The 231 5-day runs exercise the horizon logic, but only that one attempt
  carried 60 days of real-data state to the end. Low-risk configs that survive longer are the likeliest place for a
  difference that this sample would miss. `test_a_real_60_day_timeout_matches_the_engine` narrows this with two synthetic
  60-day timeouts on the real engine, both bit-identical: one carries a trailed floor, a target hit without consistency, a
  freeze and a daily lock to the horizon, and would pass on the day after it; the other never trades. They use scripted
  signals on one MNQ config, so they do not replace more real timeouts. The grid's low-risk configs remain untested by parity.
- **Null flips are counted on available signals,** not on entries taken, because parity rows do not record each entry's leg.
  The fills and balances of the null runs matched either way.

## What went wrong along the way

**The first stage 2 run crashed, and my script wrongly reported success.** At about 20:15 UTC on 2026-11-03, the machine ran
low on virtual memory. Windows logged mysqld at 4.65 GB, vmmem at 3.2 GB and Chrome at 2 GB. Python then died with an access
violation (`0xc0000005`) in pandas' `hashtable` module, and Chrome crashed at the same moment.

That was after 405 of the 480 attempts. `run_parity.cmd` used `if errorlevel 1`, which is false for a negative exit code, so
it wrote "all stages clean". I caught this because the summary said 405 done, against 480 expected.

- The script now tests `%errorlevel% neq 0`.
- The false marker is kept as `reports/E2/parity/done.false_clean_after_crash.txt`.
- The job resumed from the 405 finished rows and ran the other 75. All 405 earlier rows had parsed and matched, and the frozen
  inputs did not change between the two runs, since `require_frozen` passed on both.
- **Added after the job finished:** only `run_parity --stage mark_clean` may now write the clean marker. It recounts each stage's
  records against keys worked out from the data and the cases, not from anything the job wrote, and it removes any old marker
  first. A stage now also exits non-zero if any attempt is missing. The summary's `planned` used to be a running total, so a job
  killed at a case boundary could show `done == planned`; it is now the whole stage from the start.
- The finished evidence passes this recount: 120, 660 and 480 records, each exactly as expected, none missing, extra or
  unreadable, and no mismatches. On 2026-11-04 `mark_clean` rewrote `done.txt` from that recount, replacing the line the old script
  wrote. No parity attempt was re-run to do it.

**A browser check loaded market data, on 2026-11-04.** To open the dashboard's dock panel I made a scratch run from the backend tests'
fixture, dated 2025-03-11, which is in the OOS period. Its chart asked the backend for MES bars on that date, so the backend loaded the
whole MES file into memory, including OOS and lockbox rows. Those requests all failed with a 500 before returning a bar, because my
script had set an invalid timeframe, so no OOS price reached the page or me. I replaced the run with one dated 2023-03-07, in-sample,
and restarted the backend. That run's chart did load in-sample MES bars in the browser; none of them were read for any E2 number. This
is the gap `E2_prereg.md` section 2 names: the app can still reach those dates until E1 builds the global guard.

**Stage 1 ran twice.** After the first run I added one event bit to the simulator, `EV_TARGET_HIT`, for the fail-reason split
in `E2_prereg.md` section 7. It does not affect a trade or a balance. I re-ran stage 1 because the code had changed. Compared
across the 120 attempts, the engine and simulator outcomes were identical on every field, and the event flags differed only by
the new bit. The earlier run is kept as `reports/E2/parity/1.before_target_bit.*`.

**Four hand-built tests were wrong, not the code.** Three scenarios in `tests/test_pass_lab_parity.py` and one hand
calculation in `tests/test_pass_lab_stats.py` failed when first run. Each time, the test was what needed fixing: for example,
a bar's low went through the stop it was meant to miss. No simulator logic changed as a result.

## What this exposed about outcomes

Parity shows outcomes, so these were seen before the grid: 136 passed, 892 failed and 232 unresolved of the 1,260 attempts,
as stage totals. Individual rows were also printed while debugging. These totals do not estimate a pass rate, since the cases
were chosen for coverage, 660 of the attempts run for only 5 days, and the totals pool strategy and null. No gap against the
null was computed. No grid dimension or analysis rule was changed after seeing them (`E2_prereg.md` section 14).

## Reproducing

Evidence is in `reports/E2/parity/`, which is git-ignored: `<stage>.jsonl` holds one row per attempt with both outcomes, and
`<stage>.summary.json` the totals.

```
python -m propbt.research.pass_lab.run_parity --stage signals
python -m propbt.research.pass_lab.run_parity --stage 1
python -m propbt.research.pass_lab.run_parity --stage targeted
python -m propbt.research.pass_lab.run_parity --stage 2
python -m propbt.research.pass_lab.run_parity --stage mark_clean
python -m propbt.research.pass_lab.run_parity --stage stress
```

A smaller version runs in the gate (`tests/test_pass_lab_parity.py`): synthetic markets with forced rare events, one scripted
scenario per event, two 60-day timeouts, and the real legs on real bars over a short window. A later engine change fails it.
