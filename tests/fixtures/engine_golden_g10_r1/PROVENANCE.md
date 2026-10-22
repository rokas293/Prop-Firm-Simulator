# Provenance: the R1 engine reference (frozen)

Recorded in R1 (`git` commit e9d9b20): engine convention **v2** + the rule values of
`propbt/config/prop_rules_r1.yaml` (rules_version 2): a flat cap of 5 contracts (micros count as 1), consistency
50%, flat by 16:10 ET.

This folder was `tests/fixtures/engine_golden_g10/` until R2. It was moved, not re-recorded: R2 changed the
rules on purpose (see `../engine_golden_g10/PROVENANCE.md` and `reports/R2/golden_diff.md`), and a session or
Autopilot run stored under convention 2 carries R1's rule values, so the engine must keep reproducing these files
exactly. `tests/test_engine_golden_g10.py::test_r1_rule_set_still_reproduces_the_r1_reference` runs every case here
with `convention=V2` and `load_prop_rules("prop_rules_r1.yaml")`.

Known to be wrong against Topstep's published parameters (which is why it was superseded): the cap should be 5 minis
OR 50 micros (10:1), and the consistency line is 55%. Do not re-record and do not edit.
