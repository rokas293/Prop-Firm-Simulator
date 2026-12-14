"""Where Eval Lab results live, and how they are keyed. The key is the full tuple (strategy, params, grid, data
version, rules version, simulator code), so nothing is overwritten or taken for another result.

    <root>/<strategy>/<params_hash>/<grid_hash>/dv<N>_rules<ver>_<sim_hash>/   one job
    <root>/<strategy>/<params_hash>/cache/                                     recorded signals and bars
    <root>/<strategy>/register.jsonl                                           every config ever evaluated

The root is reports/eval_lab/ (git-ignored); for imported trade lists it is <data folder>/eval_lab_imports/jobs,
since what comes from an import stays with the licensed prices. PROPBT_EVAL_LAB_DIR overrides both.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable
from pathlib import Path

import numba
import numpy as np

from propbt.config import PROJECT_ROOT, data_dir
from propbt.data import versions
from propbt.eval_lab.grid import canonical

PACKAGE = PROJECT_ROOT / "propbt"
# What a recorded signal depends on. A change to any of these records the signals again.
ENGINE_FILES = (
    "sim/combine.py", "config/__init__.py", "data/sessions.py", "data/rolls.py", "data/loader.py",
    "data/quality.py", "data/versions.py", "config/prop_rules.yaml", "config/sessions.yaml", "config/contracts.yaml",
    "config/execution.yaml", "config/roll_calendar.yaml", "config/data_days.yaml",
)
RECORD_FILES = ("eval_lab/strategies.py", "eval_lab/market.py", "eval_lab/context.py")
# What a simulated outcome depends on, on top. A change to any of these invalidates the parity certificate.
# parity.py is here because it supplies the one null fill no engine order can express; signals.py holds the
# holding flags and policy.py the coin flip.
SIM_FILES = ("eval_lab/sim.py", "eval_lab/grid.py", "eval_lab/run.py", "eval_lab/parity.py",
             "research/pass_lab/guard.py", "research/pass_lab/fastsim.py", "research/pass_lab/grid.py",
             "research/pass_lab/signals.py", "research/pass_lab/policy.py")


class NotOverwritten(RuntimeError):
    """A write-once file exists and holds something else."""


def root() -> Path:
    override = os.environ.get("PROPBT_EVAL_LAB_DIR")
    return Path(override) if override else PROJECT_ROOT / "reports" / "eval_lab"


def import_root() -> Path:
    return root() if os.environ.get("PROPBT_EVAL_LAB_DIR") else data_dir() / "eval_lab_imports" / "jobs"


def roots() -> list[Path]:
    return list(dict.fromkeys([root(), import_root()]))


def sha(data: bytes | str, n: int = 12) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()[:n]


def _source(rel: str) -> bytes:
    """CRLF normalised, so a line-ending change alone is not a difference."""
    return (PACKAGE / rel).read_bytes().replace(b"\r\n", b"\n")


def files_hash(files: Iterable[str], extra: str = "") -> str:
    h = hashlib.sha256(extra.encode())
    for rel in sorted(set(files)):
        h.update(rel.encode())
        h.update(_source(rel))
    return h.hexdigest()[:12]


def engine_files() -> list[str]:
    return [f"engine/{p.name}" for p in sorted((PACKAGE / "engine").glob("*.py"))] + list(ENGINE_FILES)


def params_hash(strategy) -> str:
    return sha(canonical(strategy.params()))


def record_hash(strategy) -> str:
    return files_hash([*engine_files(), *RECORD_FILES, *strategy.code_files])


def sim_hash(strategy) -> str:
    libraries = f"numpy {np.__version__} numba {numba.__version__}"
    return files_hash([*engine_files(), *RECORD_FILES, *SIM_FILES, *strategy.code_files], libraries)


def data_hash(symbol: str, data_version: int) -> str:
    """The bar file's bytes: nothing here parses it."""
    with open(versions.data_paths(data_version)[symbol], "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def strategy_dir(strategy) -> Path:
    return (import_root() if strategy.kind == "trades" else root()) / strategy.id


def cache_dir(strategy, symbol: str, data_version: int) -> Path:
    return strategy_dir(strategy) / params_hash(strategy) / "cache" / f"dv{data_version}_{symbol}_{record_hash(strategy)}"


def job_dir(strategy, spec, rules_version: int) -> Path:
    grid_hash = sha(canonical(spec.to_dict()))
    key = f"dv{spec.data_version}_rules{rules_version}_{sim_hash(strategy)}"
    return strategy_dir(strategy) / params_hash(strategy) / grid_hash / key


def write_json(path: Path, value) -> None:
    """Atomic: a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(value, indent=1, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_once(path: Path, value: dict, ignore: tuple[str, ...] = ()) -> dict:
    """Write `value`, or return what is already there if it says the same (apart from `ignore`). A different
    content is refused: a pre-registration is never replaced."""
    if path.exists():
        found = read_json(path)
        strip = lambda d: {k: v for k, v in d.items() if k not in ignore}
        if strip(found) != strip(json.loads(json.dumps(value))):
            raise NotOverwritten(f"{path} exists with different content")
        return found
    write_json(path, value)
    return value
