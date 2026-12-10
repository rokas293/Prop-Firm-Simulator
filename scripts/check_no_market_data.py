"""Fail if licensed market data is about to be (or already is) committed.

The repo is public and the 1-minute bars are licensed, so CI and an optional pre-push hook run this.
It looks at what git TRACKS (the index), not at the working tree, so it sees what a CI checkout sees.
It exits 1 and lists every offender when any of these hold:

  1. a tracked .parquet / .csv / .dbn / .dbn.zst / .xlsx file (extension compared case-insensitively) is outside tests/fixtures/;
  2. a tracked file of any kind is larger than 5 MB;
  3. a tracked parquet (tests/fixtures included) has open, high, low, close AND volume columns --
     read from the parquet footer only, never the rows. A parquet that cannot be read is a failure too.

Limits: it checks the current index, not history. A file committed and later deleted is still in
history; that needs a history rewrite, not this script.

Usage:  python scripts/check_no_market_data.py [--root PATH]
"""
from __future__ import annotations

import argparse
import io
import subprocess
import sys
from pathlib import Path, PurePosixPath

DATA_SUFFIXES = (".parquet", ".csv", ".dbn", ".dbn.zst", ".xlsx")
FIXTURE_DIR = "tests/fixtures/"
MAX_BYTES = 5 * 1024 * 1024
OHLCV = frozenset({"open", "high", "low", "close", "volume"})
GITLINK_MODE = "160000"   # a submodule: no blob to size or read


def _git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(["git", *args], cwd=root, input=stdin, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def tracked_blobs(root: Path) -> list[tuple[str, str, int]]:
    """(path, blob sha, size in bytes) for every tracked file, from the index."""
    listing = _git(root, "ls-files", "-s", "-z").decode("utf-8", errors="surrogateescape")
    entries: list[tuple[str, str]] = []
    for record in filter(None, listing.split("\0")):
        meta, path = record.split("\t", 1)
        mode, sha, stage = meta.split(" ")
        if stage == "0" and mode != GITLINK_MODE:
            entries.append((path, sha))
    if not entries:
        return []
    batch = _git(root, "cat-file", "--batch-check", stdin="".join(f"{sha}\n" for _, sha in entries).encode())
    sizes = [int(line.split(" ")[2]) for line in batch.decode().splitlines()]
    return [(path, sha, size) for (path, sha), size in zip(entries, sizes, strict=True)]


def _ohlcv_columns(root: Path, sha: str) -> set[str]:
    """The OHLCV column names a parquet blob has (empty set if it lacks any)."""
    import pyarrow.parquet as pq

    schema = pq.read_schema(io.BytesIO(_git(root, "cat-file", "blob", sha)))
    return OHLCV & {name.lower() for name in schema.names}


def problems(root: Path) -> list[str]:
    found: list[str] = []
    for path, sha, size in tracked_blobs(root):
        suffix = PurePosixPath(path).suffix.lower()
        kind = next((s for s in DATA_SUFFIXES if path.lower().endswith(s)), None)   # ".dbn.zst" is two suffixes
        if kind and not path.startswith(FIXTURE_DIR):
            found.append(f"{path}: a {kind} file is tracked outside {FIXTURE_DIR} (market data must stay out of git)")
        if size > MAX_BYTES:
            found.append(f"{path}: {size:,} bytes is over the {MAX_BYTES:,}-byte limit")
        elif suffix == ".parquet":
            try:
                if _ohlcv_columns(root, sha) == OHLCV:
                    found.append(f"{path}: has open/high/low/close/volume columns, so it looks like market data")
            except Exception as exc:   # noqa: BLE001 -- any unreadable parquet must fail, whatever the reason
                found.append(f"{path}: could not read the parquet schema ({type(exc).__name__}: {exc})")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail if market data is tracked by git.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                        help="the git repo to check (default: this repo)")
    root = parser.parse_args(argv).root
    try:
        found = problems(root)
    except RuntimeError as exc:
        print(f"check_no_market_data: {exc}", file=sys.stderr)
        return 2
    if found:
        print("Market data must not be committed:", file=sys.stderr)
        for line in found:
            print(f"  - {line}", file=sys.stderr)
        return 1
    print("check_no_market_data: ok, no market data is tracked")
    return 0


if __name__ == "__main__":
    sys.exit(main())
