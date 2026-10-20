# Provenance: the v1 (pre-R1) engine reference

Recorded before R1 (convention v1: no worst-point marking, no 16:10 ET holding rule); see
`tests/fixtures/record_engine_golden_g10.py` and `reports/R1/golden_diff.md`.

## Edit after recording (G11b)

G11b changed `stats.json` to write real booleans (`run_bundle._native`) instead of the strings
`"True"` / `"False"` that `json.dumps(..., default=str)` produced for numpy booleans. That
touched this reference in **two files**, one leaf each, both `result/consistency_passed`:

| File | Leaf | Before | After |
|---|---|---|---|
| `mes_rnd_pass.json` | `result/consistency_passed` | `"True"` | `true` |
| `mes_rnd_consistency_held.json` | `result/consistency_passed` | `"False"` | `false` |

(Across both references, v1 and v2, five boolean leaves changed this way: two here, three in
`engine_golden_g10/`.) **No number, trade, equity point or verdict changed.** The accounting of
all 28 reference cases (v1 and v2) is in `reports/G11b/stats_bool_accounting.txt`: every case
reports `0 other` differences, and the only differences are the `TYPE-ONLY` string-to-boolean
leaves listed there.
