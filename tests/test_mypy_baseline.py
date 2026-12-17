"""scripts/mypy_baseline.py: the type-check gate compares mypy's errors with a baseline of the old ones. The logic
only (no mypy run); the baseline file itself is checked against mypy by CI."""
from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter

from propbt.config import PROJECT_ROOT

SCRIPT = PROJECT_ROOT / "scripts" / "mypy_baseline.py"
spec = importlib.util.spec_from_file_location("mypy_baseline", SCRIPT)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
sys.modules["mypy_baseline"] = gate
spec.loader.exec_module(gate)


def _row(file="propbt/a.py", line=3, code="arg-type", message="bad", severity="error") -> str:
    return json.dumps({"file": file, "line": line, "column": 1, "message": message, "hint": None, "code": code,
                       "severity": severity})


def test_only_errors_are_read_and_paths_use_forward_slashes():
    out = "\n".join([_row(file="propbt\\a.py"), _row(severity="note", message="see docs"), "", "not json"])
    assert gate.parse(out) == [(("propbt/a.py", "arg-type", "bad"), 3)]


def test_an_error_in_the_baseline_passes_wherever_it_moved_to():
    baseline = gate.read_baseline("propbt/a.py\targ-type\tbad\n")
    new, fixed = gate.compare(gate.parse(_row(line=99)), baseline)
    assert new == [] and not fixed


def test_a_new_error_fails_even_in_a_file_that_has_old_ones():
    baseline = gate.read_baseline("propbt/a.py\targ-type\tbad\n")
    new, _ = gate.compare(gate.parse(_row() + "\n" + _row(line=7, message="another")), baseline)
    assert new == [(("propbt/a.py", "arg-type", "another"), 7)]


def test_a_second_copy_of_a_baselined_error_is_new():
    baseline = gate.read_baseline("propbt/a.py\targ-type\tbad\n")
    new, _ = gate.compare(gate.parse(_row(line=3) + "\n" + _row(line=40)), baseline)
    assert len(new) == 1 and new[0][1] == 40


def test_a_fixed_error_is_reported_so_the_baseline_can_shrink():
    baseline = gate.read_baseline("propbt/a.py\targ-type\tbad\npropbt/b.py\tindex\tgone\n")
    new, fixed = gate.compare(gate.parse(_row()), baseline)
    assert new == [] and fixed == Counter({("propbt/b.py", "index", "gone"): 1})


def test_the_baseline_file_round_trips_sorted():
    entries = Counter({("b.py", "x", "m"): 2, ("a.py", "y", "n"): 1})
    text = gate.write_baseline(entries)
    assert text == "a.py\ty\tn\nb.py\tx\tm\nb.py\tx\tm\n" and gate.read_baseline(text) == entries


def test_the_committed_baseline_is_well_formed_and_sorted():
    lines = (PROJECT_ROOT / "mypy-baseline.txt").read_text(encoding="utf-8").splitlines()
    assert lines == sorted(lines) and all(len(line.split("\t", 2)) == 3 for line in lines)
