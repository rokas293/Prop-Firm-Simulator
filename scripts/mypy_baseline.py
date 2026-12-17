"""Run mypy and compare its errors with the baseline of the ones that existed when the gate was added.

    python scripts/mypy_baseline.py            # CI: fail on any error that is not in mypy-baseline.txt
    python scripts/mypy_baseline.py --update   # rewrite the baseline from the current errors (to SHRINK it)

An entry is `file<TAB>code<TAB>message`, one line per occurrence, sorted, with no line numbers: moving code does
not move the baseline, a new error of any kind fails even in a file that has old ones, and an error that was fixed
shows up as "fixed" until the baseline is regenerated. Configuration is in pyproject.toml ([tool.mypy]).
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "mypy-baseline.txt"
Entry = tuple[str, str, str]


def parse(output: str) -> list[tuple[Entry, int]]:
    """mypy's `--output json` lines -> [(entry, line number)] for the errors (notes are not errors)."""
    found = []
    for raw in output.splitlines():
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        row = json.loads(raw)
        if row.get("severity") != "error":
            continue
        message = " ".join(str(row["message"]).split())
        found.append(((str(row["file"]).replace("\\", "/"), str(row.get("code") or ""), message), int(row["line"])))
    return found


def read_baseline(text: str) -> Counter[Entry]:
    out: Counter[Entry] = Counter()
    for line in text.splitlines():
        if line.strip():
            file, code, message = line.split("\t", 2)
            out[(file, code, message)] += 1
    return out


def write_baseline(entries: Counter[Entry]) -> str:
    return "".join("\t".join(e) + "\n" for e in sorted(entries.elements()))


def compare(current: list[tuple[Entry, int]], baseline: Counter[Entry]) -> tuple[list[tuple[Entry, int]], Counter[Entry]]:
    """(the errors beyond the baseline, with their lines; the baseline entries no longer produced)."""
    left = Counter(baseline)
    new = []
    for entry, line in sorted(current, key=lambda item: (item[0], item[1])):
        if left[entry] > 0:
            left[entry] -= 1
        else:
            new.append((entry, line))
    return new, +left


def run_mypy() -> str:
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--output", "json", "--no-error-summary"],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    if result.returncode not in (0, 1):      # 2 = mypy itself failed (bad config, crash), not "found errors"
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"mypy failed to run (exit {result.returncode})")
    return result.stdout


def main(argv: list[str]) -> int:
    current = parse(run_mypy())
    if "--update" in argv:
        BASELINE.write_text(write_baseline(Counter(entry for entry, _ in current)), encoding="utf-8", newline="\n")
        print(f"wrote {len(current)} baseline entries to {BASELINE.name}")
        return 0
    baseline = read_baseline(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else Counter()
    new, fixed = compare(current, baseline)
    for (file, code, message), line in new:
        print(f"{file}:{line}: error: {message}  [{code}]")
    if fixed:
        print(f"note: {sum(fixed.values())} baseline error(s) no longer occur; "
              "run `python scripts/mypy_baseline.py --update` to shrink mypy-baseline.txt")
    print(f"mypy: {len(current)} error(s), {len(current) - len(new)} in the baseline, {len(new)} new")
    return 1 if new else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
