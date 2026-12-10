"""scripts/check_no_market_data.py: the guard that keeps licensed market data out of the public repo."""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from propbt.config import PROJECT_ROOT

SCRIPT = PROJECT_ROOT / "scripts" / "check_no_market_data.py"
spec = importlib.util.spec_from_file_location("check_no_market_data", SCRIPT)
guard = importlib.util.module_from_spec(spec)
sys.modules["check_no_market_data"] = guard
spec.loader.exec_module(guard)

OHLCV = {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [10]}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    return tmp_path


def _track(repo: Path, rel: str, data: bytes | pd.DataFrame = b"x") -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, pd.DataFrame):
        data.to_parquet(path)
    else:
        path.write_bytes(data)
    _git(repo, "add", "-f", rel)   # the index is what the guard reads; no commit needed


def test_a_clean_repo_passes(repo):
    _track(repo, "README.md", b"hello")
    _track(repo, "src/a.py", b"x = 1\n")
    assert guard.problems(repo) == []
    assert guard.main(["--root", str(repo)]) == 0


def test_an_empty_repo_passes(repo):
    assert guard.problems(repo) == []


@pytest.mark.parametrize("name", ["MNQ_1m.parquet", "data/news_events.csv", "x.dbn", "deep/er/Bars.PARQUET", "NEWS.CSV", "tv_export.xlsx", "data/contracts/raw/MNQU1.DBN.ZST"])
def test_data_extensions_outside_the_fixtures_dir_fail_whatever_the_case(repo, name):
    _track(repo, name, b"not really data")
    found = guard.problems(repo)
    assert len(found) >= 1 and name in found[0]
    assert guard.main(["--root", str(repo)]) == 1


def test_fixtures_may_hold_csv_and_dbn_and_innocent_parquets(repo):
    _track(repo, "tests/fixtures/rows.csv", b"a,b\n1,2\n")
    _track(repo, "tests/fixtures/tiny.dbn", b"x")
    _track(repo, "tests/fixtures/golden/equity.parquet", pd.DataFrame({"time": [1], "equity": [50000.0]}))
    assert guard.problems(repo) == []


def test_a_lookalike_dir_is_not_the_fixtures_dir(repo):
    _track(repo, "tests/fixtures_extra/rows.csv", b"a\n")
    _track(repo, "mytests/fixtures/rows.csv", b"a\n")
    assert len(guard.problems(repo)) == 2


def test_bars_hidden_in_a_fixture_parquet_still_fail(repo):
    _track(repo, "tests/fixtures/innocent_name.parquet", pd.DataFrame(OHLCV))
    found = guard.problems(repo)
    assert len(found) == 1 and "open/high/low/close/volume" in found[0]


def test_ohlcv_columns_are_matched_case_insensitively_and_all_five_are_needed(repo):
    _track(repo, "tests/fixtures/upper.parquet", pd.DataFrame({k.upper(): v for k, v in OHLCV.items()}))
    _track(repo, "tests/fixtures/four.parquet", pd.DataFrame({k: v for k, v in OHLCV.items() if k != "volume"}))
    found = guard.problems(repo)
    assert len(found) == 1 and "upper.parquet" in found[0]


def test_the_size_limit_is_exactly_five_mebibytes(repo):
    limit = 5 * 1024 * 1024
    assert guard.MAX_BYTES == limit
    _track(repo, "ok.bin", b"\0" * limit)
    assert guard.problems(repo) == []
    _track(repo, "too_big.bin", b"\0" * (limit + 1))
    found = guard.problems(repo)
    assert len(found) == 1 and "too_big.bin" in found[0]


def test_the_size_limit_applies_inside_the_fixtures_dir_too(repo):
    _track(repo, "tests/fixtures/huge.json", b"\0" * (5 * 1024 * 1024 + 1))
    assert len(guard.problems(repo)) == 1


def test_an_unreadable_parquet_fails_rather_than_passing_silently(repo):
    _track(repo, "tests/fixtures/broken.parquet", b"this is not a parquet file")
    found = guard.problems(repo)
    assert len(found) == 1 and "could not read the parquet schema" in found[0]


def test_untracked_and_ignored_files_are_not_looked_at(repo):
    (repo / "local.parquet").write_bytes(b"x")   # present on disk, never added
    (repo / ".gitignore").write_text("*.csv\n")
    (repo / "ignored.csv").write_text("a\n")
    _track(repo, ".gitignore", b"*.csv\n")
    assert guard.problems(repo) == []


def test_it_reads_the_index_not_the_working_tree(repo):
    _track(repo, "tests/fixtures/g.parquet", pd.DataFrame({"time": [1]}))
    pd.DataFrame(OHLCV).to_parquet(repo / "tests/fixtures/g.parquet")   # edited after `git add`, not re-added
    assert guard.problems(repo) == []


def test_a_directory_that_is_not_a_git_repo_is_an_error_not_a_pass(tmp_path, capsys):
    assert guard.main(["--root", str(tmp_path)]) == 2
    assert "check_no_market_data" in capsys.readouterr().err


def test_cli_exit_codes_and_messages(repo):
    _track(repo, "MNQ_1m.parquet", b"x")
    bad = subprocess.run([sys.executable, str(SCRIPT), "--root", str(repo)], capture_output=True, text=True, check=False)
    assert bad.returncode == 1 and "MNQ_1m.parquet" in bad.stderr
    _git(repo, "rm", "-q", "--cached", "-f", "MNQ_1m.parquet")
    good = subprocess.run([sys.executable, str(SCRIPT), "--root", str(repo)], capture_output=True, text=True, check=False)
    assert good.returncode == 0 and "ok" in good.stdout


def test_this_repo_passes():
    assert guard.problems(PROJECT_ROOT) == []
