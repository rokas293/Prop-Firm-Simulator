"""What E2 was pre-registered against (docs/experiments/E2_prereg.md section 6). A runner calls
`require_frozen` before it simulates anything, so a silent edit to the engine, the strategy, the rules, the
data or a library stops the run instead of quietly mixing results from two setups.

Text files are hashed with CRLF normalised to LF, so a line-ending change alone is not a difference. The
bar files are hashed as raw bytes: nothing here parses them.
"""
from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path
from typing import Dict, List, Optional

from propbt.config import PROJECT_ROOT

MANIFEST_PATH = PROJECT_ROOT / "docs" / "experiments" / "E2_inputs.json"

TEXT_DIRS = ("propbt/engine", "propbt/strategy", "propbt/data")
TEXT_FILES = (
    "propbt/sim/combine.py",
    "propbt/config/__init__.py",
    "propbt/config/strategy_session_open.yaml",
    "propbt/config/prop_rules.yaml",
    "propbt/config/sessions.yaml",
    "propbt/config/contracts.yaml",
    "propbt/config/execution.yaml",
    "propbt/research/pass_lab/guard.py",
    "propbt/research/pass_lab/grid.py",
    "propbt/research/pass_lab/policy.py",
    "propbt/research/pass_lab/signals.py",
    "propbt/research/pass_lab/fastsim.py",
)
DATA_FILES = ("MNQ_1m.parquet", "MES_1m.parquet")
LIBRARIES = ("numpy", "pandas", "pyarrow", "numba")


class FrozenInputsChanged(RuntimeError):
    """An input E2 was pre-registered against is different now."""


def _text_sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _raw_sha(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def input_manifest(root: Path = PROJECT_ROOT, include_data: bool = True) -> Dict[str, object]:
    files: Dict[str, str] = {}
    for rel in TEXT_DIRS:
        for path in sorted((root / rel).rglob("*.py")):
            files[path.relative_to(root).as_posix()] = _text_sha(path)
    for rel in TEXT_FILES:
        files[rel] = _text_sha(root / rel)
    manifest: Dict[str, object] = {"files": files}
    if include_data:
        manifest["data"] = {rel: _raw_sha(root / rel) for rel in DATA_FILES}
    versions = {"python": platform.python_version()}
    for name in LIBRARIES:
        versions[name] = __import__(name).__version__
    manifest["versions"] = versions
    return manifest


def changed_inputs(frozen: Dict[str, object], current: Dict[str, object]) -> List[str]:
    """Every key whose value differs, is missing, or is new (`data` only if both sides have it)."""
    changes: List[str] = []
    for section in ("files", "data", "versions"):
        if section not in frozen or section not in current:
            continue
        before, now = frozen[section], current[section]
        changes += [f"{section}: {key}" for key in sorted(set(before) | set(now)) if before.get(key) != now.get(key)]
    return changes


def require_frozen(manifest_path: Path = MANIFEST_PATH, root: Path = PROJECT_ROOT) -> None:
    frozen = json.loads(manifest_path.read_text(encoding="utf-8"))
    changes = changed_inputs(frozen, input_manifest(root))
    if changes:
        raise FrozenInputsChanged("pre-registered inputs changed: " + "; ".join(changes))


def write_manifest(base_commit: str, manifest_path: Optional[Path] = None) -> Path:
    path = manifest_path if manifest_path is not None else MANIFEST_PATH
    manifest = {"base_commit": base_commit, **input_manifest()}
    path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path
