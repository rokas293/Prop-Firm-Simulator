# A1: native engine vs the TradingView screen

Run 2026-12-10 for #37. MNQ, 2R, 1 contract, **in-sample only** (2021-07-16 to 2024-10-13). Costs are identical on both
sides: $0.65 a side and 1 tick of slippage on stop and market fills.

```
python -m propbt.research.a1_tv_compare --export data/tv_A1_MNQ.xlsx --tz Europe/Dublin
```

The export (TradingView Deep Backtesting, `MNQ1!`, 5m bars) lives in the git-ignored `data/` folder.

## Verdict
The port reproduces the screen: given the screen's own timing, it takes the same trades. On the **logged** rule the
result is weaker (profit factor **1.104** against the screen's 1.141). A1 stays killed.

## Three trade lists
- **TradingView:** the screen. It put entry orders live at 09:50 and went flat at 16:00, not 09:45 and 15:55.
- **Aligned:** the native engine with the screen's timing. Compares the engines and the data.
- **Rules:** the native engine on the logged rule.

Loss limits and target are off in both native runs, so neither stops early.

| year | TradingView: trades / net / PF | Aligned: trades / net / PF | Rules: trades / net / PF |
|---|---|---|---|
| 2021 (from July) | 118 / $3,886 / 1.543 | 116 / $4,049 / 1.593 | 116 / $2,387 / 1.322 |
| 2022 | 257 / $2,353 / 1.081 | 253 / $2,343 / 1.083 | 254 / $2,816 / 1.100 |
| 2023 | 256 / $1,070 / 1.058 | 253 / $941 / 1.052 | 253 / $645 / 1.037 |
| 2024 (to 13 Oct) | 202 / $2,605 / 1.165 | 199 / $2,518 / 1.161 | 198 / $1,384 / 1.085 |
| **all** | **833 / $9,914 / 1.141** | **821 / $9,851 / 1.143** | **821 / $7,231 / 1.104** |

## Aligned vs TradingView

| | outside roll weeks | roll weeks |
|---|---|---|
| days either traded / both | 769 / 768 | 65 / 52 |
| same direction | 100% | 100% |
| same exit reason | 98.6% | 98.1% |
| entry price within 1 tick | 100% | 23.1% |
| exit price within 1 tick | 94.5% | 19.6% |
| median entry difference | 0 points | 81 points |
| net P&L, aligned / TradingView | $9,218 / $9,548 | $632 / $366 |

The bar set in advance (outside roll weeks: direction at least 95%, median entry difference at most 1 tick) is met.

**Every difference outside roll weeks:**
- **Flat exits, 42 days:** half a point median, 1.5 at most. We fill at the close of the last bar before 16:00,
  TradingView at the next bar's open. Net effect under $1.
- **Early-close days, 11 days (ours $276 lower):** there is no 15:55 bar, so the screen carried the position into the
  evening session or later. The engine flattens at the day's last bar, as the account rules require.
- **The one day only we traded, 2023-11-27:** the screen still held its position from 2023-11-24, an early close.

**Roll weeks** (the week of each quarterly expiry):
- The price series differ by about 81 points at the median. Our inference: our series keeps the expiring contract
  until expiry, and TradingView's has already moved to the next one.
- Our bars have no 09:30 to 09:45 data on the 13 expiry Fridays, so the engine does not trade them.

**Bar size and fill model** made almost no difference: entries agree to the tick, and only one trade in each native run
depended on the assumed order of prices within a bar (its entry bar also reached the stop).

## Rules vs aligned: what the five minutes changed
The screen's late start was not neutral. Rules net $2,620 less than aligned:

| days | rules | aligned |
|---|---|---|
| 764 with the same direction | $15,959 | $6,910 |
| 56 where the direction flipped | −$8,582 | $2,708 |

Entering from 09:45 gets better prices on most days, but also takes early breaks that then reverse.

**Do not read this as a reason to delay the entry.** It was found by looking at in-sample results, and the delayed
version is itself below the 1.15 bar. A delayed entry is a new idea and is logged before it is tested.

## Under Topstep rules
`python run.py a1` runs one Combine attempt from 2021-07-16. It **failed** on the maximum loss limit after 149 trading
days and 145 trades, ending at $49,998. That is a single attempt, not a pass rate; pass rates against random entries
are the Eval Lab's job.

## Known limits
- A stop-loss that the market gaps through fills at the stop price (see `docs/ARCHITECTURE.md`).
- Roll weeks trade whatever contract the data holds; that is a property of the data, not of A1.
- Only 2R was run on real bars.
