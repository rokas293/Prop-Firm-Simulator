"""Data versions (#47). A result records which one it was computed on; absent means 1.

  1  the original files, `<data dir>/<ROOT>_1m.parquet`: each contract held until expiry. Never rewritten.
  2  `<data dir>/v2/<ROOT>_1m.parquet`: rolled by volume (propbt/data/rolls.py). It exists only once
     `v2/manifest.json` does, which `propbt.data.build_v2` writes after every check passes.

MNQ and MES only have a version 2. Switch dates come from the committed calendar, not from the data.
"""
from __future__ import annotations

from pathlib import Path

from propbt.config import data_dir, load_data_paths, load_default_data_version
from propbt.data import rolls

DATA_VERSIONS = (1, 2)
V2_ROOTS = ("MNQ", "MES")
V2_DIRNAME = "v2"
MANIFEST = "manifest.json"


class DataVersionUnavailable(FileNotFoundError):
    """The version was asked for and this data folder does not hold it."""


def check_version(version: int) -> int:
    if version not in DATA_VERSIONS:
        raise ValueError(f"unknown data version {version!r}; known: {DATA_VERSIONS}")
    return int(version)


def v2_dir() -> Path:
    return data_dir() / V2_DIRNAME


def v2_ready() -> bool:
    return (v2_dir() / MANIFEST).is_file()


def default_version() -> int:
    """For NEW work only: data.yaml's `default_version`, and never 2 without a manifest."""
    wanted = check_version(load_default_data_version())
    return wanted if wanted == 1 or v2_ready() else 1


def data_paths(version: int) -> dict[str, Path]:
    if check_version(version) == 1:
        return load_data_paths()
    if not v2_ready():
        raise DataVersionUnavailable(f"data version 2 is not built: no {v2_dir() / MANIFEST}")
    return {root: v2_dir() / f"{root}_1m.parquet" for root in V2_ROOTS}


def roll_schedule(symbol: str, version: int) -> rolls.RollSchedule | None:
    """The switches a position may not be held across. None for version 1, whose switches fall in the
    weekend after expiry, when nothing can be traded -- and so every existing result is unchanged."""
    if check_version(version) == 1:
        return None
    calendar = rolls.read_calendar()
    if symbol not in calendar:
        raise DataVersionUnavailable(f"the roll calendar has no {symbol}")
    return rolls.schedule_from_calendar(calendar[symbol])
