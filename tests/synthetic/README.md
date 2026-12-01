# Synthetic market tests

`propbt/data/synthetic.py` generates a deterministic market (1-minute MNQ/MES/ZN bars in the licensed files' exact
schema, plus a news calendar) so CI, which has no licensed data, can still run the strongest checks: no-look-ahead
truncation/scramble, Autopilot-vs-offline parity, stepper streaming equivalence, bot+human coupling, the daily lock.

It is **not** a model of any real price path. Nothing fitted on it means anything about markets, and nothing in it
is licensed. The generator draws only integers and uses only IEEE-exact arithmetic, so a seed gives the same bits on
Windows and Linux (`frame_digest`). Prices are integer ticks, so every float is exact.

```
python -m propbt.data.synthetic --out DIR [--seed N]     # then PROPBT_DATA_DIR=DIR
```

Default calendar: three blocks, `2023-02-27..03-24` (US DST 2023-03-12), `2024-01-29..02-23` (Presidents' Day
closed, 2024-02-19) and `2025-03-03..03-21` (US DST 2025-03-09), each with one outage. They sit where the real tests'
hardcoded dates sit; nothing is committed (the leak guard refuses OHLCV parquets), the bars are regenerated per run.

## How the 292 `needs_data` tests are handled

`classification.json` has an entry for **every** `needs_data` test (`test_classification.py` fails if one is added,
removed or left unexplained). It was made by running them all on the synthetic market:

    python -m pytest [app/backend/tests] -p tests.synthetic.plugin --synthetic-market --synthetic-select all -m needs_data --junitxml=...

| class | meaning | what runs in CI |
|---|---|---|
| **a** | passes **unchanged** on synthetic bars | the original test, via `-p tests.synthetic.plugin --synthetic-market -m needs_data` (the plugin keeps only the class-a ids) |
| **b** | passes after a small date/window/value change | a **port** (new test, marker `synthetic`) named in the entry's `port`; the original is untouched |
| **c** | inherently about the licensed bars (real goldens, the real calendar, the git-ignored E2 cache) | nothing; stays real-data-only, with the reason in the entry |

Rules for changing things:
- A test that needs a market feature the generator lacks is fixed in the **generator**, with the structural reason
  in its docstring, never by bending a test. A generator change changes every synthetic result: re-record with
  `python -m tests.fixtures.record_synthetic_golden`, review the diff, and update `classification.json` if a class moved.
- The original tests, `tests/engine_golden.py`, `tests/fixtures/engine_golden_g10*`, the engine, the strategy and
  `propbt/config/*.yaml` are never edited for this. `meta.config_hash` in the goldens is the sha256 of `strategy.yaml`'s bytes.
- Ported and golden tests run with `PROPBT_DATA_DIR` pointed at the generated market for the module (fixture
  `synthetic_env`), and empty every process cache that remembers bars (`support.reset_caches`) on the way in and out,
  so they work with or without the licensed data on the machine and in any order.

## Vacuity audit

A test that compares two empty results passes on any market. `tests/synthetic/audit.py` records, per test, what the
engine saw while it ran (steppers, fills by type, rejections, decision records, news events):

    python -m pytest [app/backend/tests] -p tests.synthetic.plugin -p tests.synthetic.audit --synthetic-market -m needs_data --synthetic-audit=audit.json

Every class **a** entry in `classification.json` carries a `vacuity` verdict: `clear` (not flagged), `confirmed`
(flagged by assertion shape or zero entries, with what it exercised) or `ported` (the original can pass on an empty
premise; a synthetic test with the premise asserted is named in `port`; the original stays and keeps running).

Files: `support.py` (data dir, cache reset), `plugin.py` (the opt-in pytest plugin), `golden_cases.py` +
`tests/fixtures/synthetic_golden/` (the synthetic golden set; `data_fingerprint.json` is the market's digest, checked
first), `test_*_synth.py` (ports), `test_generator.py` (the generator's contract), `test_classification.py` (the guard).
