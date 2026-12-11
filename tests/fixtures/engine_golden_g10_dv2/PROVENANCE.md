# Engine references on data version 2 (#47)

Recorded with `python -m tests.fixtures.record_engine_golden_g10 --data-version 2`: the same engine, strategy, rules
and windows as `../engine_golden_g10/`, on the volume-rolled bars. Only the cases whose bars differ between the two
versions are here (4 of 14). The other ten are covered by the version 1 references, which are unchanged.

| case | contract switch (ET) | trades v1 → v2 | net before commission v1 → v2 | final balance v1 → v2 | verdict |
|---|---|---|---|---|---|
| mnq_news_2021_12 | Sun 2021-12-12 18:00 | 23 → 25 | $32.00 → $193.50 | $50,002.10 → $50,161.00 | incomplete, both |
| mnq_news_2022_03 | Mon 2022-03-14 18:00 | 15 → 15 | -$45.00 → $52.00 | $49,935.50 → $50,032.50 | incomplete, both |
| mnq_real_news_2023_03 | Mon 2023-03-13 18:00 | 51 → 53 | -$44.50 → -$146.50 | $49,889.20 → $49,784.60 | incomplete, both |
| mnq_combine_attempt_2023_03 | Mon 2023-03-13 18:00 | 39 → 41 | -$158.50 → -$224.00 | $49,790.80 → $49,722.70 | incomplete, both |

## Where the differences come from

1. **Before the switch nothing changes.** Bars are identical, and so are the fills (0, 4, 66 and 52 leading fills in
   the order above; the 2021-12 window starts after its switch). `test_the_version_2_differences_start_at_the_roll`
   checks this.
2. **From the switch on, the bars are the next contract's.** Price level differs by the calendar spread (about 1.5
   points in December 2021 and March 2022, about 123 in March 2023), and the highs, lows and volume of each minute are
   the busier contract's. Stops and targets are 10 to 15 points away, so some trades end the other way, which also
   changes which later signals find a position already open.
3. **Expiry Friday has a New York session.** Version 1 stops at 09:29 ET, when the old contract expires. In the three
   cases that reach that Friday, version 2 takes one more New York open trade (09:33).
4. **No position or order is carried across a switch** in these four: no "closed for roll" fill (the rules are flat by
   16:10 ET).
