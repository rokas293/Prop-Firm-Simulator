"""The synthetic dashboard fixture: the exact shape of the real results file, seeded, marked, and blind to E2's data."""
from __future__ import annotations

import json
import subprocess
import sys
import textwrap

import numpy as np
import pytest

from propbt.config import PROJECT_ROOT
from propbt.research.pass_lab import fixture
from propbt.research.pass_lab.aggregate import (
    CAVEAT, RESULTS_PATH, pooled_summary, results_document, summarize_config, summarize_instrument, summarize_stress,
)
from propbt.research.pass_lab.fixture import FIXTURE_PATH, build_fixture, write_fixture
from propbt.research.pass_lab.grid import PassLabConfig, RISK_USD, TARGET_R
from propbt.research.pass_lab.fastsim import first_per_bar
from propbt.research.pass_lab.report_only import ANTI_A_ROW, GROSS_BLOCKS, LABEL_ABOVE, LABEL_NOT_ABOVE, gross_r_summary, placebo_fields
from propbt.research.pass_lab.stats import evidence
from tests.test_pass_lab_aggregate import DAYS, N, STARTS, WEIGHTS, fake_arrays
from tests.test_pass_lab_report_only import small_market


@pytest.fixture(scope="module")
def doc() -> dict:
    return json.loads(json.dumps(build_fixture(), allow_nan=False))


def shape(value):
    """The keys of every nested dict. Lists are described by their first item; numbers are one kind."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [shape(value[0])] if len(value) else []
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    return type(value).__name__


def real_document() -> dict:
    """The real aggregator, on fake per-start outcomes: one full risk-by-target block, so neighbours resolve."""
    configs = [PassLabConfig(r, t, 2, None, True, 0.55, "first_signal") for r in RISK_USD for t in TARGET_R]
    rows = [summarize_config(fake_arrays(0.2, 0.1, seed=i, joint=str(i)), STARTS, WEIGHTS, DAYS) for i in range(len(configs))]
    rng = np.random.default_rng(0)
    for row in rows:
        row.update(placebo_fields(rng.integers(0, 3, (ANTI_A_ROW + 1, N)).astype(np.int8), row["null_pass_rate"]))
    data = summarize_instrument("MNQ", configs, rows)
    data["start_dates"] = [d.isoformat() for d in STARTS]
    for entry in data["top10"]:
        entry["stress"] = summarize_stress(fake_arrays(0.2, 0.1)["status"], WEIGHTS[60])
    market, bars, signals = small_market()
    data["gross_r"] = gross_r_summary(market, bars["wall_day"], first_per_bar(signals), np.unique(bars["wall_day"]), blocks=(2, 1), resamples=20)
    for row in data["gross_r"]:      # this market has a few days, so its blocks are short; the real keys are these
        for version in ("per_signal", "per_trade"):
            row[version]["ci"] = {f"L{block}": row[version]["ci"]["L2"] for block in GROSS_BLOCKS}
    pooled = pooled_summary({"MNQ": data})
    data.pop("_distinct")
    for row in data["configs"]:
        row.pop("_null_rates")
    return json.loads(json.dumps(results_document({"MNQ": data}, pooled, "x", "abc", "2026-01-01T00:00:00+00:00")))


def differences(real, fake, path="") -> list:
    """Where two shapes disagree. A None on either side means "undefined here", which the other may define, and
    `gap_by_year` is keyed by data rather than by schema."""
    if path.endswith("gap_by_year") or "NoneType" in (real, fake):
        return []
    if isinstance(real, dict) and isinstance(fake, dict):
        out = [f"{path}.{k}: only on one side" for k in sorted(set(real) ^ set(fake))]
        return out + [d for k in sorted(set(real) & set(fake)) for d in differences(real[k], fake[k], f"{path}.{k}")]
    if isinstance(real, list) and isinstance(fake, list):
        return [d for r, f in zip(real, fake) for d in differences(r, f, f"{path}[]")]
    return [] if real == fake else [f"{path}: {real} vs {fake}"]


def test_the_fixture_has_exactly_the_shape_the_real_aggregator_writes(doc):
    fake = shape({k: v for k, v in doc.items() if k != "synthetic"})
    fake["instruments"] = {"MNQ": fake["instruments"]["MNQ"]}
    assert differences(shape(real_document()), fake) == []


def test_every_config_row_has_the_same_keys_on_both_instruments(doc):
    keys = {frozenset(r) for data in doc["instruments"].values() for r in data["configs"]}
    assert len(keys) == 1


def test_it_says_synthetic_and_only_the_real_writer_owns_the_real_path(doc):
    assert doc["synthetic"] is True
    assert "synthetic" in doc["headline"].lower()
    assert FIXTURE_PATH != RESULTS_PATH
    assert "results" not in FIXTURE_PATH.parts
    assert doc["caveat"] == CAVEAT


def test_the_real_document_does_not_claim_to_be_synthetic():
    assert "synthetic" not in real_document()


def test_the_same_seed_gives_the_same_file_and_another_seed_does_not(tmp_path):
    a, b, c = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    write_fixture(a), write_fixture(b), write_fixture(c, seed=1)
    assert a.read_bytes() == b.read_bytes()
    assert a.read_bytes() != c.read_bytes()


def test_it_covers_both_instruments_both_arms_and_the_full_grid(doc):
    assert set(doc["instruments"]) == {"MNQ", "MES"}
    for data in doc["instruments"].values():
        assert data["n_nominal"] == len(data["configs"]) == 640
        assert {r["session_arm"] for r in data["configs"]} == {"first_signal", "ny_only"}
        assert len(data["start_dates"]) == 779
        assert len(data["benchmark"]) == 20
    assert doc["instruments"]["MES"]["n_distinct"] == 480
    assert doc["instruments"]["MNQ"]["n_distinct"] == 384


def test_duplicates_are_consistent_with_the_rows_they_point_to(doc):
    for data in doc["instruments"].values():
        by_id = {r["id"]: r for r in data["configs"]}
        representatives = [r for r in data["configs"] if r["duplicate_of"] is None]
        assert len(representatives) == data["n_distinct"]
        assert sum(r["duplicates"] for r in representatives) == 640
        for row in data["configs"]:
            if row["duplicate_of"] is not None:
                first = by_id[row["duplicate_of"]]
                assert first["duplicate_of"] is None and first["gap"] == row["gap"] and first["duplicates"] == row["duplicates"]


def test_each_row_adds_up(doc):
    for data in doc["instruments"].values():
        for row in data["configs"]:
            assert row["gap"] == pytest.approx(row["pass_rate"] - row["null_pass_rate"])
            split = row["fail_split"]
            assert split["passed"] + split["mll"] + split["dll_dead"] + split["timeout"] == pytest.approx(1.0)
            assert split["timeout_target_hit"] <= split["timeout"]
            if not row["dll_on"]:
                assert split["dll_dead"] == 0.0
            assert len(row["days_to_pass_hist"]) == 60
            assert len(row["accounts_curve"]) == 10
            assert all(a <= b for a, b in zip(row["accounts_curve"], row["accounts_curve"][1:]))
            low, high = row["gap_ci"]["L60"]
            assert low <= row["gap"] <= high


def test_undefined_values_are_none_and_the_evidence_flag_uses_the_real_rule(doc):
    undefined = 0
    for data in doc["instruments"].values():
        benchmark = np.array(data["benchmark"])
        for row in data["configs"]:
            assert row["evidence"] == evidence(row["gap"], row["gap_ci"]["L60"][0], benchmark)
            if row["pass_rate"] == 0:
                undefined += 1
                assert row["accounts_per_pass"] is None and row["to_pass"]["median_days"] is None
                assert row["sample_start"]["passed"] is None
    assert undefined > 0


def test_the_top_10_is_ranked_by_gap_and_never_lists_a_duplicate(doc):
    for data in doc["instruments"].values():
        by_id = {r["id"]: r for r in data["configs"]}
        rows = [by_id[t["id"]] for t in data["top10"]]
        assert len(rows) == 10
        assert all(r["duplicate_of"] is None for r in rows)
        assert [r["gap"] for r in rows] == sorted((r["gap"] for r in rows), reverse=True)
        assert data["largest_gap_id"] == rows[0]["id"]


def test_its_labels_are_the_real_aggregators_words():
    assert fixture.LABEL_ABOVE == LABEL_ABOVE and fixture.LABEL_NOT_ABOVE == LABEL_NOT_ABOVE


def test_each_rotation_value_is_that_rotations_largest_gap_so_the_ranges_stay_inside_it(doc):
    for data in doc["instruments"].values():
        largest = data["placebo"]["largest_rotation"]
        assert largest == max(data["placebo"]["rotation_values"])
        assert all(r["placebo_gap_range"][1] <= largest for r in data["configs"])
        assert data["placebo"]["above_rotations"] == (data["largest_gap"] > largest)


def test_it_exercises_the_one_instrument_only_state(doc):
    assert doc["instruments"]["MES"]["evidence_ids"]
    assert not doc["instruments"]["MNQ"]["evidence_ids"]


def test_the_generator_opens_no_parity_cache_or_market_file():
    """Watched from inside a fresh interpreter: every file opened while it imports and runs."""
    script = textwrap.dedent(f"""
        import sys
        opened = []
        sys.addaudithook(lambda event, args: opened.append(str(args[0])) if event == "open" and args and isinstance(args[0], (str, bytes)) else None)
        import tempfile, pathlib
        from propbt.research.pass_lab import fixture
        with tempfile.TemporaryDirectory() as d:
            fixture.write_fixture(pathlib.Path(d) / "x.json")
        print("\\n".join(opened))
    """)
    result = subprocess.run([sys.executable, "-c", script], cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    opened = [line.replace("\\", "/").lower() for line in result.stdout.splitlines()]
    assert any(path.endswith("x.json") or path.endswith("x.tmp") for path in opened), "the watch saw nothing"
    forbidden = (".parquet", ".npz", ".jsonl", "reports/e2/cache", "reports/e2/parity", "reports/e2/grid", "reports/e2/results")
    assert [p for p in opened if any(word in p for word in forbidden)] == []


def test_the_generator_imports_nothing_from_the_data_side_of_the_experiment():
    names = {line.split()[1] for line in open(fixture.__file__, encoding="utf-8") if line.startswith(("from propbt", "import propbt"))}
    assert names == {"propbt.config", "propbt.research.pass_lab.grid"}
