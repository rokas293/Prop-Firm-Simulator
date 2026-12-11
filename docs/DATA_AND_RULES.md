# Data & Topstep rules

Pointed to from `CLAUDE.md`. Covers the raw data (Databento) and the exact
Topstep $50k Combine rules the `propbt` engine models. See also
`docs/ARCHITECTURE.md` for where these get consumed (`propbt/data/`,
`propbt/engine/prop_rules.py`).

## Instruments & data

- **Data source:** Databento, 1-minute OHLCV parquet for **MES** (Micro
  E-mini S&P 500), **MNQ** (Micro E-mini Nasdaq-100), and **ZN** (10-Year
  T-Note, full-size). Files store OHLCV with a tz-aware UTC `ts_event`
  index and no embedded symbol/expiration/roll metadata. Resample up to
  higher timeframes as needed; never resample down. Start development on
  MES/MNQ; bring ZN in once specs/limits below are wired.
- **Where the files live:** in the git-ignored `data/` folder at the project
  root (`MES_1m.parquet`, `MNQ_1m.parquet`, `ZN_1m.parquet`, `news_events.csv`).
  Set `PROPBT_DATA_DIR` to use another folder (absolute, or relative to the
  project root). `propbt.config.data_dir()` is the one place that resolves it;
  relative paths in `data.yaml` and `legs.news.events_path` are taken from it.
  `PROPBT_NEWS_EVENTS_PATH` still overrides just the app's calendar file.
- **Timestamps:** Databento is UTC. Store everything internally as
  tz-aware UTC. Convert to `America/New_York` for session logic. Handle
  DST correctly — never hardcode UTC offsets.
- **Contract rolls:** front-month futures roll quarterly. Do NOT hold
  positions across a roll boundary and flag roll days. If using a
  continuous/back-adjusted series, remember back-adjustment preserves
  *point distances* (which is what static SL/TP care about) but shifts
  absolute levels; raw stitching creates phantom gaps.
- **What today's MNQ/MES files do (known defect, #47):** they are unadjusted
  and **hold each contract until it expires** (checked on every in-sample
  expiry: last bar 09:29 ET on the third Friday, next bar Sunday 18:00 ET).
  So expiry week runs on the thinning contract, that Friday has no New York
  session, and the price jumps by the calendar spread over the weekend. How
  the files were downloaded is not recorded, but the per-contract download
  stitched hold-to-expiry reproduces them bar for bar. ZN is stitched the same way and
  is far worse, because its liquidity moves weeks before expiry, so **the app
  does not serve ZN** for now. `estimate_roll_days` in the loader is only a
  guess and does not describe these files.
- **Per-contract download:** `scripts/fetch_contracts.py` fetches each MNQ/MES
  contract from Databento to `<data dir>/contracts/` (the `fetch` extra; key
  from `DATABENTO_API_KEY` only). It shows the cost and stops unless run with
  `--download`. `scripts/fetch_dataset_condition.py` saves which days
  Databento marks as degraded (a free metadata call).
- **Data versions (#47).** Version **1** is the files above. Version **2** is
  MNQ/MES rolled by volume, in `<data dir>/v2/`, built from the contract files
  (`propbt/data/rolls.py`). It exists only with `v2/manifest.json`.
  - Build: `python -m propbt.data.build_v2 --tv-export FILE --tv-tz ZONE`. It
    writes the manifest only if every check passes; the committed report is
    [data/DATA_V2_CHECK.md](data/DATA_V2_CHECK.md).
  - Roll rule: switch at the open (18:00 ET) of the first trading day after one
    on which the next contract traded more than the current one. Never back,
    never forced. Prices unadjusted. Switch dates: the committed
    `propbt/config/roll_calendar.yaml`.
  - Nothing is carried across a switch: a position is closed on the last bar of
    the old contract (**closed for roll**) and working orders are cancelled, in
    the engine and in manual replay. Version 1 has no switches.
  - Every result records `data_version` (absent = 1). A stored session or run
    stays on its own version. The default for new work is `default_version` in
    `propbt/config/data.yaml` (2 since 2026-12), never 2 without the manifest (without it, 1).
    Pass Lab (E2) still reads version 1 only and says so in its header.
- **Data-day flags (#47).** Bars are never removed or filled in. The flags are
  committed in `propbt/config/data_days.yaml` (`propbt/data/quality.py`),
  written by the version 2 build, and apply to both data versions.
  - **Degraded** (UTC dates Databento marks): shown in replay, used as is.
  - **Excluded** (a trading day with 60 or more consecutive minutes missing;
    only 2025-11-28 so far): backtests, Combine attempts and A1 open no
    position on it and cancel working orders. Manual orders are not affected.
  - Pass Lab does not read the flag. No in-sample day is excluded, and a test
    fails if one ever is.
- **Sparse bars** (Databento emits a bar only when a trade occurs).
  MES/MNQ are dense; **ZN has ~10x more small intra-session gaps** in thin
  hours because it simply doesn't trade every minute. Do NOT forward-fill
  synthetic prices — leave bars sparse and make `resample.py` and the
  strategy tolerate missing minutes. Caveat for strategy logic:
  window-based calcs (ATR/consolidation over "K bars", swing lookbacks)
  count *bars*, so on ZN a K-bar window spans more wall-clock time than on
  MES. Where a window is meant to represent elapsed time, define it in
  minutes and derive the bar count, or document that it's bar-count-based.
- **No look-ahead, ever** (the propbt engine's specific convention — the
  FXR manual-replay sim broker has its own, documented in `docs/archive/FXR_SPEC.md`
  section 3). A decision made on bar `t` may only use data with timestamp
  ≤ close of bar `t`. Execution happens at bar `t+1` open (or as a
  limit/stop fill within `t+1`). This rule is non-negotiable and every
  strategy/engine change must preserve it. Add tests for it.

### Contract specs

| Symbol | Point value | Tick size | Tick value |
|--------|-------------|-----------|------------|
| MES    | $5 / point  | 0.25 pt   | $1.25      |
| MNQ    | $2 / point  | 0.25 pt   | $0.50      |
| ZN     | $1,000 / pt | 1/64 pt   | $15.625    |

(Full-size for reference: ES $50/pt, NQ $20/pt. MES/MNQ are micros; **ZN is
a full-size contract** — 10Y T-Note, price quoted in points and 32nds, tick
= 1/64 pt. Its point value is large, so position sizing and risk behave
very differently from the micros.)

## Topstep $50k Combine rules (model these exactly)

Rules as of **R2 (rules_version 3, checked 2026-10-22 against Topstep's own help center)** — a single
`PropRules` config object (`propbt/config/prop_rules.yaml`), all values overridable. The earlier values
(R1, rules_version 2) are frozen in `prop_rules_r1.yaml`: they had the cap and the consistency line wrong
(below), and old sessions, Autopilot runs and the R1 golden reference keep being judged by them. Sources
(re-verify there before trusting any of it for real money):

- *Trading Combine Parameters* — https://help.topstep.com/en/articles/8284197-trading-combine-parameters
- *Consistency at Topstep* — https://help.topstep.com/en/articles/8284208-consistency-at-topstep
- *Daily Loss Limit in the Trading Combine and Express Funded Account* —
  https://help.topstep.com/en/articles/10490293-daily-loss-limit-in-the-trading-combine-and-express-funded-account

- **Profit target:** +$3,000 cumulative (account balance reaches $53,000).
- **Maximum Loss Limit (trailing drawdown):** starts at $2,000 below start
  balance (floor = $48,000). It **trails on end-of-day balance**: after
  each trading day closes, `mll = max(mll, eod_balance - 2000)`. Once EOD
  balance reaches **$52,000**, the MLL **freezes at $50,000** and never
  trails again.
  - **Breach = fail**, and it is checked against **live intraday equity**
    (realized + open PnL) on every bar. If intraday equity ever touches
    the current MLL floor → the Combine attempt fails immediately.
- **Daily Loss Limit:** $1,000. If the day's drawdown from that day's
  starting balance reaches −$1,000, the account is **locked for the rest
  of that day** (flatten and stop trading). This does NOT fail the
  Combine — it just ends the day. Topstep: "The Daily Loss Limit (DLL) is
  **optional** in the Trading Combine®" and "Triggering it is not a rule
  violation — it's a forced break for the rest of that session" (positions
  closed, orders cancelled, no new trades until 5 PM CT). R2 models that
  choice: `daily_loss_limit.enabled` in `prop_rules.yaml` (default `true`,
  the stricter research setting); `false` loads as no daily lock at all.
- **Consistency rule (R2: 55%, no rounding):** Topstep: "Your single best day of profit must stay at
  or below **55%** of your Profit Target", with the formula "Best Day ÷ 0.55 = Total Profit Needed" and
  "It is not rounded, and there is no buffer" (the old 50% target had a quiet buffer). The page's rule
  text says *Profit Target* but its formula and worked example divide by *total profit*; the engine
  implements the formula: **best day ≤ 0.55 × total profit**, so the target effectively rises with
  the best day (a $1,800 best day needs $1,800 ÷ 0.55 = $3,273, not $3,000). Checked once the
  profit target is reached and re-checked on every later bar (more profit can dilute an early big day).
  The best day **locks at 3:10 PM CT** (= 16:10 ET, `holding.flat_by_et`): with every position flat by
  then and no entries until the reopen, a trading day's realized P&L cannot change after that moment,
  so the tracker's per-trading-day best day is the same number. R1 had 50%.
- **Position limit (R2: 5 minis OR 50 micros, summed across instruments):** Topstep's $50K Combine
  allows "5 minis or 50 micros" and "Micros and minis count at a **10:1** ratio". R1 modelled "5
  contracts, a micro counts as 1" (Topstep does not do that), which would have capped a micro
  strategy at one tenth of its real size. The cap is now in **mini-equivalents**
  (`position_limit.max_mini_equivalents: 5.0`, `micro_weight: 0.1`): a full-size contract (a mini, ZN)
  weighs 1.0, a micro 0.1, and the open weights of all instruments add up — 30 MNQ + 20 MES = 5.0 is at
  the cap, 51 micros is over it. Comparisons use a 1e-9 tolerance (50 × 0.1 is 5.000000000000003 in
  floats). The weight applies under engine convention v3 only (below). A custom rule set keeps
  `micro_weight` 1.0, a plain count of contracts.
- **Trading day boundary** (critical — governs daily loss reset AND the
  EOD balance for the MLL trail): the Topstep/CME trading day runs
  **18:00 ET → 17:00 ET** next day (5:00 PM CT reset), with the
  17:00–18:00 ET maintenance halt (already visible as the recurring 1h
  gap in the data). The Daily Loss Limit resets, and the EOD balance that
  trails the MLL is stamped, at this **17:00/18:00 ET boundary — NOT
  midnight and NOT the NY equity close.** Consequence: attribute every
  session to the CME trading day it falls within, so Asia (20:00 ET), the
  following London (03:00 ET), and NY (09:30 ET) all belong to ONE
  trading day and share one daily loss limit and one EOD stamp.
- **No holding past the close** (`holding.flat_by_et: "16:10"` in `prop_rules.yaml`): every position
  must be closed before **3:10:00 PM CT = 4:10 PM ET**, each weekday (so nothing is held overnight
  or into the weekend); Topstep's risk desk starts flattening at 3:08 PM CT, and trading resumes at
  5:00 PM CT = 18:00 ET (the `globex_reopen` anchor). Source: Topstep help center, "When and what
  products can I trade" (https://intercom.help/topstep-llc/en/articles/8284206-when-and-what-products-can-i-trade).
  Re-verify there before relying on it. Since R1, `load_prop_rules()` reads `holding.flat_by_et` and
  turns the engine's `no_overnight` rule on at that time (no entries from 16:10 until the 18:00
  reopen), so the offline research metric, Autopilot and the manual-session preset all judge the same
  holding rule. Numbers recorded before R1 did not flatten at 16:10 and are not comparable
  (see "Engine convention" below).
- **Engine convention (R1)** (`propbt/engine/convention.py`; `max_loss_limit.breach_check:
  bar_adverse_extreme` in `prop_rules.yaml`, which `load_prop_rules()` refuses to read as anything
  else): **v2** (default) judges the account at each bar's *worst point* — every open position at
  its adverse extreme, summed — so an MLL breach or a daily lock that a bar touched is seen even if
  it closed back above it, and a forced flatten fills at the **worse of the bar close and the price
  the threshold was crossed at**, plus adverse slippage. Known limitation: with several open
  positions or an overlay account the flatten price is the close plus slippage (the crossing price is
  not attributable to one position). **v1** (close-marked, no holding rule) is frozen so a run or
  session recorded under it keeps reproducing; it is recorded as `engine_convention` on bundles,
  sessions, Autopilot runs and compare results (absent = 1), and every side-by-side view warns when
  two versions are shown together.
- **Engine convention v3 (R2)** (default): v2 plus the position cap in mini-equivalents. The other R2
  rule changes (55% consistency, the optional daily loss limit) are *rule values*, which a stored
  session carries with itself, so they do not need the convention; the cap weight is engine behaviour,
  so v1/v2 runs keep counting contracts. The reference outputs are kept: `tests/fixtures/engine_golden_g10_v1/`
  (pre-R1), `engine_golden_g10_r1/` (R1: v2 + `prop_rules_r1.yaml`, still reproduced exactly by the
  engine) and `engine_golden_g10/` (R2: v3 + the live yaml), each with a `PROVENANCE.md`.
  **A pass rate, fail reason or trade count recorded before R2 is not comparable with one after it**
  (it can only have been *more* conservative on consistency and cap). `reports/R2/` records how every R1
  headline result moved.
- **Commissions:** round-turn per contract, configurable **per
  instrument** (micros ~$0.75–$1.30 round-turn; **ZN is a full-size
  contract with its own, higher round-turn — give it a separate config
  value**, don't reuse the micro number). With ~20 trades/day, commissions
  materially affect pass rate, so they must be in from day one.

> Rules change periodically. Keep them in config, cite this file's
> "verified 2026" note, and re-verify before trusting results for real
> money.
