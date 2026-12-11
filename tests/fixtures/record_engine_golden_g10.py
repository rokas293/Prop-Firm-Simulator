"""Records the engine reference (tests/fixtures/engine_golden_g10/ = R2; the R1 one is engine_golden_g10_r1/,
the pre-R1 one engine_golden_g10_v1/; both are frozen and are never re-recorded).

Run ONCE, with the engine as it stood before `run_backtest`'s bar loop was
extracted into a stepper (the recorded files carry the git HEAD they came
from). It is not part of the test run: re-recording after the refactor would
defeat the gate. Usage, from the repo root:

    python -m tests.fixtures.record_engine_golden_g10 [case_name ...]

`--data-version 2` records `engine_golden_g10_dv2/` instead: only the cases a contract roll changes (#47).
It never touches a version 1 reference.
"""
from __future__ import annotations

import subprocess
import sys
import time

from tests.engine_golden import (
    CASES, CASES_BY_NAME, FIXTURE_DIR, FIXTURE_DIR_DV2, data_available, dumps, run_case, touches_a_roll,
)


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # pragma: no cover -- provenance is best-effort
        return "unknown"


def main(names: list[str]) -> None:
    version = 1
    if "--data-version" in names:
        at = names.index("--data-version")
        version = int(names[at + 1])
        del names[at:at + 2]
    out_dir = FIXTURE_DIR if version == 1 else FIXTURE_DIR_DV2
    out_dir.mkdir(parents=True, exist_ok=True)
    provenance = {
        "git_head": _git("rev-parse", "HEAD"),
        "git_dirty_engine_files": _git("status", "--porcelain", "--", "propbt"),
        "recorded_with": "R2: EngineStepper, convention v3 (v2 + the position cap in mini-equivalents, micro = 0.1) + prop_rules.yaml rules_version 3 (consistency 55%, optional daily loss limit, 16:10 ET holding); reviewed against reports/R2/golden_diff.md. The R1 reference is tests/fixtures/engine_golden_g10_r1/, the pre-R1 one engine_golden_g10_v1/",
    }
    if version == 2:
        provenance["recorded_with"] = "data version 2 (docs/data/DATA_V2_CHECK.md), engine convention v3, prop_rules.yaml"
    cases = [CASES_BY_NAME[n] for n in names] if names else CASES
    if version == 2:
        cases = [c for c in cases if touches_a_roll(c)]
    for case in cases:
        if not data_available(case.symbol):
            print(f"SKIP {case.name}: no {case.symbol} data file")
            continue
        t0 = time.time()
        out = run_case(case, data_version=version)
        base = out_dir / case.name
        payload = {"provenance": provenance, "summary": out["summary"], "stats": out["stats"], "meta": out["meta"]}
        base.with_suffix(".json").write_text(dumps(payload), encoding="utf-8")
        out["equity"].to_parquet(out_dir / f"{case.name}.equity.parquet", index=False)
        if out["trades"] is not None:
            out["trades"].to_parquet(out_dir / f"{case.name}.trades.parquet", index=False)
        s = out["summary"]
        print(
            f"{case.name:30s} {time.time() - t0:5.1f}s fills={len(s['fills']):4d} rej={len(s['rejections']):3d} "
            f"bars={s['equity_curve_n']:6d} -> {s['combine']['status']} {s['combine']['fail_reason']} "
            f"bal={s['combine']['final_balance']:.2f}"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
