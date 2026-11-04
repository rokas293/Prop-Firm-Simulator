"""The grid's wiring, run end to end on a small synthetic market in a temp dir: every `run_grid` stage, the digest, and `aggregate.main`.

Nothing here reads a real bar, a real cache or reports/E2. The stages hold no research logic of their own (their parts are tested one
by one elsewhere); this checks that the parts are connected: files land where the next stage looks, the Top 10 feeds the stress
stage, the digest gates the aggregator, and the document that comes out has the shape the fixture and the backend expect.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from propbt.config import load_prop_rules, load_sessions
from propbt.data.sessions import session_anchor_utc
from propbt.research.pass_lab import aggregate, freeze, run_grid
from propbt.research.pass_lab.cache import load_arrays, merged_path, save_arrays
from propbt.research.pass_lab.fixture import build_fixture
from propbt.research.pass_lab.grid import PassLabConfig, all_configs
from propbt.research.pass_lab.signals import bar_chunk, merge_chunks
from tests.test_pass_lab_fixture import differences, shape
from tests.test_pass_lab_parity import walk

RULES = load_prop_rules()
SESSIONS = load_sessions()
TAG = freeze.PRE_GRID_TAG


def _subset():
    """Every risk x target pair for two settings combinations, so each config's neighbours exist, as in the real grid."""
    wanted = {(1, None, True, 0.55, "first_signal"), (2, 1500.0, False, 0.50, "ny_only")}
    return [c for c in all_configs() if (c.max_trades, c.profit_stop, c.dll_on, c.consistency, c.session_arm) in wanted]


def _write_cache(cache_dir: Path, symbol: str, seed: int) -> None:
    """About 190 trading days, so more than 120 start dates for the longest bootstrap block, across the 2023 fall-back Sunday; noisy bars,
    signals from both legs in every session."""
    df = walk("2023-06-05 00:00:00", 270, seed, scale=2.0)
    rng = np.random.default_rng(seed)
    first_day = dt.date(2023, 6, 6)
    chunk = bar_chunk(df, session_anchor_utc(first_day, "globex_reopen", SESSIONS), df.index[-1] + pd.Timedelta(minutes=1), SESSIONS)
    n = 1500
    picks = np.sort(rng.choice(len(chunk["ts_ns"]), n, replace=False))
    chunk.update(
        sig_ts_ns=chunk["ts_ns"][picks], sig_leg=rng.integers(0, 2, n).astype(np.int8),
        sig_side=rng.choice([-1, 1], n).astype(np.int8), sig_sl=rng.choice([8.0, 10.0, 12.0], n),
    )
    bars, signals = merge_chunks([chunk], RULES)
    save_arrays(merged_path(symbol, "bars", cache_dir), bars)
    save_arrays(merged_path(symbol, "signals", cache_dir), signals)


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture(scope="module")
def grid(tmp_path_factory):
    """The whole pipeline once. The module patches only paths and the two gates (the tag and the digest), pointing them at a temp git repo."""
    root = tmp_path_factory.mktemp("plumbing")
    cache_dir, grid_dir = root / "cache", root / "grid"
    digest_path = root / "E2_grid_digest.json"
    (root / "readme.txt").write_text("x", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "anchor")
    _git(root, "tag", "-a", TAG, "-m", "anchor")
    for symbol, seed in (("MNQ", 1), ("MES", 2)):
        _write_cache(cache_dir, symbol, seed)

    mp = pytest.MonkeyPatch()
    subset = _subset()
    assert len(subset) == 40
    for module in (run_grid, aggregate):
        mp.setattr(module, "all_configs", lambda: subset)
        mp.setattr(module, "load_merged", functools.partial(run_grid.load_merged, cache_dir=cache_dir))
        mp.setattr(module, "GRID_DIR", grid_dir)
        for name in ("config_path", "placebo_path", "stress_path", "gross_r_path"):
            mp.setattr(module, name, functools.partial(getattr(run_grid, name), grid_dir=grid_dir))
    mp.setattr(run_grid, "PROGRESS", root / "progress.json")
    mp.setattr(run_grid, "write_grid_digest", functools.partial(freeze.write_grid_digest, digest_path=digest_path, root=root))
    mp.setattr(aggregate, "require_runner_ready", lambda: None)
    mp.setattr(aggregate, "require_grid_digest", lambda g: _require_digest(g, digest_path, root))
    mp.setattr(aggregate, "RESULTS_PATH", root / "results" / "pass_lab.json")
    mp.setattr(aggregate, "tag_commit", lambda: freeze.tag_commit(root, TAG))
    yield {"root": root, "grid_dir": grid_dir, "digest_path": digest_path, "mp": mp, "subset": subset}
    mp.undo()


def _require_digest(grid_dir: Path, digest_path: Path, root: Path) -> None:
    problems = freeze.grid_digest_problems(grid_dir, digest_path=digest_path, root=root, tag=TAG)
    if problems:
        raise freeze.GridDigestProblem("; ".join(problems))


def test_aggregate_refuses_before_the_digest_exists(grid):
    run_grid.run(("MNQ", "MES"), None, ("base", "placebo", "gross_r"))
    with pytest.raises(freeze.GridDigestProblem):
        aggregate.main()


def test_every_stage_writes_what_the_next_one_reads(grid):
    root, subset = grid["grid_dir"], grid["subset"]
    for symbol in ("MNQ", "MES"):
        assert len(list((root / symbol).glob("*.npz"))) == len(subset)
        assert len(list((root / "placebo" / symbol).glob("*.npz"))) == len(subset)
        assert (root / "gross_r" / f"{symbol}.json").exists()
        base = load_arrays(root / symbol / f"{subset[0].id}.npz")
        assert base["status"].shape[0] == 21
        assert load_arrays(root / "placebo" / symbol / f"{subset[0].id}.npz")["status"].shape[0] == 21
        assert len(json.loads((root / "gross_r" / f"{symbol}.json").read_text(encoding="utf-8"))) == 8
    assert not (root / "stress").exists()


def test_the_stress_stage_runs_exactly_the_top_10_and_the_digest_covers_every_file(grid):
    run_grid.run(("MNQ", "MES"), None, ("stress", "digest"))
    for symbol in ("MNQ", "MES"):
        ids = aggregate.top10_ids(symbol)
        assert len(ids) == len(set(ids)) == 10
        on_disk = sorted(p.stem for p in (grid["grid_dir"] / "stress" / symbol).glob("*.npz"))
        assert on_disk == sorted(ids)
    digest = json.loads(grid["digest_path"].read_text(encoding="utf-8"))
    n_files = sum(1 for p in grid["grid_dir"].rglob("*") if p.is_file())
    assert digest["n_files"] == n_files == len(digest["files"]) > 0
    assert digest["pre_grid_commit"] == freeze.tag_commit(grid["root"], TAG)


def test_a_stage_run_twice_changes_nothing(grid):
    before = {p: p.read_bytes() for p in grid["grid_dir"].rglob("*") if p.is_file()}
    run_grid.run(("MNQ", "MES"), None, ("base", "placebo", "gross_r", "stress"))
    assert {p: p.read_bytes() for p in grid["grid_dir"].rglob("*") if p.is_file()} == before


def test_aggregate_refuses_until_the_digest_is_committed_and_a_changed_file_breaks_it(grid):
    with pytest.raises(freeze.GridDigestProblem, match="not committed"):
        aggregate.main()
    _git(grid["root"], "add", "-A")
    _git(grid["root"], "commit", "-q", "-m", "digest")
    victim = next((grid["grid_dir"] / "MNQ").glob("*.npz"))
    original = victim.read_bytes()
    victim.write_bytes(original + b"0")
    with pytest.raises(freeze.GridDigestProblem, match="differs from the digest"):
        aggregate.main()
    victim.write_bytes(original)


def test_aggregate_writes_a_document_with_the_shape_the_backend_and_fixture_share(grid):
    aggregate.main()
    doc = json.loads(aggregate.RESULTS_PATH.read_text(encoding="utf-8"))
    assert doc["meta"]["pre_grid_commit"] == freeze.tag_commit(grid["root"], TAG)
    assert set(doc["instruments"]) == {"MNQ", "MES"}
    fake = shape({k: v for k, v in build_fixture().items() if k != "synthetic"})
    # Different configs and a smaller grid, so compare the schema one level down: the keys of every part, not the lengths.
    for symbol in ("MNQ", "MES"):
        data, fixture = doc["instruments"][symbol], fake["instruments"][symbol]
        assert not set(data) ^ set(fixture), set(data) ^ set(fixture)
        assert len(data["configs"]) == len(grid["subset"])
        assert differences(shape(data["configs"][0]), fixture["configs"][0]) == []
        assert len(data["top10"]) == 10
        for entry in data["top10"]:
            assert differences(shape(entry), fixture["top10"][0]) == []
            assert entry["stress"] is not None
        assert data["placebo"] is not None and len(data["gross_r"]) == 8
        assert differences(shape(data["max_t"]), fixture["max_t"]) == []
    assert not set(doc) ^ set(fake) - {"synthetic"}
    assert doc["pooled"]["oos_eligible"] in (True, False)
    assert (doc["pooled"]["top3"] == []) == (not doc["pooled"]["oos_eligible"])
