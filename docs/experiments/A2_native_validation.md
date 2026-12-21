# A2: native engine vs the TradingView screen

Run 2026-12-21 for the native screen's cross-check. MNQ, 2R, 1 contract, **in-sample only** (2021-07-16 to 2024-10-11), data
version 2. Costs are identical on both sides: $0.65 a side, 1 tick of slippage on stop and market fills.

```
python -m propbt.eval_lab screen a2 --instrument MNQ
python -m propbt.research.a2_tv_compare --export data/tv_A2_MNQ.xlsx --tz Europe/Dublin
```

The export (TradingView Deep Backtesting, `MNQ1!`, 5m bars) lives in the git-ignored `data/` folder. Rules and the comparison
bar were logged before any native run (EXPERIMENT_LOG.md, "A2 native port"; screen block in "A2 on the native screen").

## Verdict
**The native screen reproduces TradingView's: 595 trades each, profit factor 1.068 against 1.067, net $1,943 against $1,936.**
A2 stays killed. By the rules in its block it is KILLED natively too: profit factor 1.068 is below 1.15, and 2022 carries 70.7%
of the net profit (the same figure on the TradingView list is 60.3%).

**What this does and does not show.** The port's open points (stop and target basis, the same-bar reclaim, the window, the flat
time) were read from the TradingView list before the native run, so agreement on those is by construction. What the run tests is
the rest: which days trade, on which side, at which bar, over 3.2 years of real bars with the engine's own fills. 595 of 595
days, all in the same direction, is a real check of the machinery, not of A2's edge.

## Three trade lists
- **TradingView:** the screen. It fills its "flat by 15:55" exit at 16:00.
- **Aligned:** the native engine with flat at 16:00. Aligned vs TradingView is bar handling, the fill model and the data only.
- **Rules:** the native engine on the logged rule (flat 15:55). This is the run the screen's verdict is judged on.

Loss limits and target are off in both native runs, so neither stops early.

| year | TradingView: trades / net / PF | Aligned: trades / net / PF | Rules: trades / net / PF |
|---|---|---|---|
| 2021 (from July) | 85 / $894 / 1.286 | 85 / $885 / 1.282 | 85 / $888 / 1.283 |
| 2022 | 181 / $1,168 / 1.114 | 181 / $1,264 / 1.125 | 181 / $1,374 / 1.136 |
| 2023 | 188 / -$661 / 0.923 | 188 / -$660 / 0.923 | 188 / -$844 / 0.902 |
| 2024 (to 11 Oct) | 141 / $535 / 1.079 | 141 / $552 / 1.082 | 141 / $525 / 1.078 |
| **all** | **595 / $1,936 / 1.067** | **595 / $2,041 / 1.071** | **595 / $1,943 / 1.068** |

## Aligned vs TradingView

| | outside roll weeks | roll weeks |
|---|---|---|
| days either / both traded | 540 / 540 | 55 / 55 |
| same direction | 100% | 100% |
| same exit reason | 99.3% | 100% |
| entry price within 1 tick | 100% | 94.5% |
| exit price within 1 tick | 98.5% | 94.5% |
| median entry / exit difference | 0 / 0 points | 0 / 0 points |
| net P&L, aligned / TradingView | $2,530 / $2,424 | -$489 / -$488 |

The bar set in advance (outside roll weeks: direction at least 95%, median entry difference at most 1 tick) is met. Roll weeks
agree too, unlike A1's on data version 1: version 2 rolls by volume, as TradingView's series does.

**Every day that differs (15 of 595).** Differences are reported, not closed.
- **2022-11-25, an early-close day (aligned $97.50 higher):** there is no 15:55 bar, so the screen carried the position past
  the close and exited later (on its stop); the engine flattens at the day's last bar, as the account rules require. This one
  day is $97.50 of the $105 gap between the aligned run and TradingView, as the same early-close days were for A1.
- **Flat exits, 7 days, 0.5 points each way:** same exit reason, the exit price differs by two ticks; net effect $1 a day. As
  for A1: we fill at the close of the last bar, TradingView at the next bar's open.
- **Two roll-week days (2023-12-12, 2024-06-17):** the exit prices are 212 and 264 points apart, the net P&L within $1.50. The
  two price series sit at different levels in a roll week, as in A1.
- **Five days, 5 to 72 points apart on the exit (2021-09-13, 2021-12-09, 2024-04-12, 2024-06-05, 2024-07-03):** three have a
  different exit reason (stop against target). **Not traced individually.** The native run takes the stop first when one bar
  reaches both levels, and 51 native trades have an entry bar that also reached their stop (7 have an exit bar that reached
  both), which is the likely place for such differences; that is a guess, not a finding.

## Rules vs aligned: what the 16:00 flat time changed
Entries are identical; the exits and the trades that depend on them differ (99.7% same exit reason). By year the native result
moves from the aligned run by +$3 (2021), +$110 (2022), -$184 (2023) and -$27 (2024). The native screen's verdict is on the
**rules** run.
