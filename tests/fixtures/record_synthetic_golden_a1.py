"""Records A1's synthetic goldens (tests/fixtures/synthetic_golden_a1/). Results derived from generated
bars only.

    python -m tests.fixtures.record_synthetic_golden_a1
"""
from __future__ import annotations

from collections import Counter

from tests.engine_golden import dumps
from tests.synthetic.a1_golden_cases import CASES, FIXTURE_DIR, run_case
from tests.synthetic.support import use_synthetic_data


def main() -> None:
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    with use_synthetic_data():
        for name in CASES:
            out = run_case(name)
            (FIXTURE_DIR / f"{name}.json").write_text(dumps(out), encoding="utf-8", newline="\n")
            exits = Counter(t["exit_type"] for t in out["trades"])
            print(f"{name:24s} trades={len(out['trades']):3d} {dict(exits)} -> {out['combine']['status']}")


if __name__ == "__main__":
    main()
