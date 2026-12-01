"""Records the SYNTHETIC golden set (tests/fixtures/synthetic_golden/): the engine's results on the generated
market of propbt/data/synthetic.py, plus the fingerprint of that market. Re-record only on purpose (a generator
change, or an engine change you have reviewed): the test fails first on the fingerprint, then on the goldens.

    python -m tests.fixtures.record_synthetic_golden [case_name ...]
"""
from __future__ import annotations

import json
import sys
import time

import numpy as np
import pandas as pd

from propbt.data import synthetic as syn
from tests.engine_golden import dumps, run_case
from tests.synthetic.golden_cases import CASES, CASES_BY_NAME, FIXTURE_DIR
from tests.synthetic.support import use_synthetic_data

FINGERPRINT = FIXTURE_DIR / "data_fingerprint.json"


def main(names: list[str]) -> None:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    versions = {"numpy": np.__version__, "pandas": pd.__version__}
    provenance = {
        "market": "synthetic (propbt/data/synthetic.py), never licensed data",
        "generator_version": syn.GENERATOR_VERSION, "seed": syn.DEFAULT_SEED, **versions,
        "recorded_with": "the engine as it stands: EngineStepper, convention v3, prop_rules.yaml rules_version 3",
    }
    with use_synthetic_data():
        if not names:
            FINGERPRINT.write_text(json.dumps({
                "generator_version": syn.GENERATOR_VERSION, "seed": syn.DEFAULT_SEED, **versions,
                "digests": syn.spec_fingerprint(),
            }, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        for case in ([CASES_BY_NAME[n] for n in names] if names else CASES):
            t0 = time.time()
            out = run_case(case)
            payload = {"provenance": provenance, "summary": out["summary"], "stats": out["stats"], "meta": out["meta"]}
            (FIXTURE_DIR / f"{case.name}.json").write_text(dumps(payload), encoding="utf-8", newline="\n")
            out["equity"].to_parquet(FIXTURE_DIR / f"{case.name}.equity.parquet", index=False)
            if out["trades"] is not None:
                out["trades"].to_parquet(FIXTURE_DIR / f"{case.name}.trades.parquet", index=False)
            s = out["summary"]
            print(f"{case.name:36s} {time.time() - t0:5.1f}s fills={len(s['fills']):4d} rej={len(s['rejections']):3d} "
                  f"-> {s['combine']['status']} {s['combine']['fail_reason']} bal={s['combine']['final_balance']:.2f}")


if __name__ == "__main__":
    main(sys.argv[1:])
