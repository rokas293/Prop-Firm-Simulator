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
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from propbt.config import PROJECT_ROOT, data_dir

MANIFEST_PATH = PROJECT_ROOT / "docs" / "experiments" / "E2_inputs.json"
GRID_DIGEST_PATH = PROJECT_ROOT / "docs" / "experiments" / "E2_grid_digest.json"
PRE_GRID_TAG = "e2-pre-grid"

TEXT_DIRS = ("propbt/engine", "propbt/strategy", "propbt/data")
TEXT_FILES = (
    "propbt/sim/combine.py",
    "propbt/config/__init__.py",
    "propbt/config/strategy_session_open.yaml",
    "propbt/config/prop_rules.yaml",
    "propbt/config/sessions.yaml",
    "propbt/config/contracts.yaml",
    "propbt/config/execution.yaml",
    "propbt/config/data.yaml",
    "propbt/research/pass_lab/guard.py",
    "propbt/research/pass_lab/grid.py",
    "propbt/research/pass_lab/policy.py",
    "propbt/research/pass_lab/signals.py",
    "propbt/research/pass_lab/fastsim.py",
    # Amendment 2 item 7: everything that turns the frozen inputs above into a reported number.
    "propbt/research/pass_lab/report_only.py",
    "propbt/research/pass_lab/stats.py",
    "propbt/research/pass_lab/aggregate.py",
    "propbt/research/pass_lab/run_grid.py",
    "propbt/research/pass_lab/freeze.py",
    "propbt/research/pass_lab/cache.py",
    "propbt/research/pass_lab/run_signals.py",
)
DATA_FILES = ("MNQ_1m.parquet", "MES_1m.parquet")
# What the grid actually reads. `np.savez` output is not reproducible, so re-recording the same signals changes these.
CACHE_FILES = tuple(f"reports/E2/cache/{symbol}_{kind}.npz" for symbol in ("MNQ", "MES") for kind in ("bars", "signals"))
LIBRARIES = ("numpy", "pandas", "pyarrow", "numba")


class FrozenInputsChanged(RuntimeError):
    """An input E2 was pre-registered against is different now."""


class GridDigestProblem(RuntimeError):
    """The grid's files are not the ones recorded in the committed digest."""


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
        # The bar files live in the data dir (PROPBT_DATA_DIR, default data/) for the real repo; any other root
        # is taken as self-contained. Keys stay the bare file names, as in the committed E2 manifest.
        data_root = data_dir() if root == PROJECT_ROOT else root
        manifest["data"] = {rel: _raw_sha(data_root / rel) for rel in DATA_FILES}
        # "missing" rather than no entry, so a deleted cache file is a difference and not a skipped check.
        manifest["cache"] = {rel: _raw_sha(root / rel) if (root / rel).exists() else "missing" for rel in CACHE_FILES}
    versions = {"python": platform.python_version()}
    for name in LIBRARIES:
        versions[name] = __import__(name).__version__
    manifest["versions"] = versions
    return manifest


def changed_inputs(frozen: Dict[str, object], current: Dict[str, object]) -> List[str]:
    """Every key whose value differs, is missing, or is new (`data` only if both sides have it)."""
    changes: List[str] = []
    for section in ("files", "data", "cache", "versions"):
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


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True)


def tag_commit(root: Path = PROJECT_ROOT, tag: str = PRE_GRID_TAG) -> Optional[str]:
    found = _git(root, "rev-parse", "--verify", "--quiet", f"{tag}^{{commit}}")
    return found.stdout.decode().strip() if found.returncode == 0 else None


def anchor_problems(manifest_path: Path = MANIFEST_PATH, root: Path = PROJECT_ROOT, tag: str = PRE_GRID_TAG) -> List[str]:
    """The manifest alone anchors nothing: one commit could change a frozen file and the manifest together. So both are
    compared with the commit tagged before the grid, which must be an ancestor of HEAD."""
    commit = tag_commit(root, tag)
    if commit is None:
        return [f"the tag {tag} does not exist"]
    if _git(root, "merge-base", "--is-ancestor", commit, "HEAD").returncode != 0:
        return [f"{tag} is not an ancestor of HEAD"]
    current = manifest_path.read_bytes().replace(b"\r\n", b"\n")
    rel = manifest_path.relative_to(root).as_posix()
    tagged = _git(root, "show", f"{commit}:{rel}")
    problems = [] if tagged.returncode == 0 and tagged.stdout.replace(b"\r\n", b"\n") == current else [f"{rel} differs from {tag}"]
    for name in sorted(json.loads(current)["files"]):
        blob = _git(root, "show", f"{commit}:{name}")
        path = root / name
        if blob.returncode != 0 or not path.exists() or blob.stdout.replace(b"\r\n", b"\n") != path.read_bytes().replace(b"\r\n", b"\n"):
            problems.append(f"{name} differs from {tag}")
    return problems


def require_anchored(manifest_path: Path = MANIFEST_PATH, root: Path = PROJECT_ROOT, tag: str = PRE_GRID_TAG) -> None:
    problems = anchor_problems(manifest_path, root, tag)
    if problems:
        raise FrozenInputsChanged("not anchored to the pre-grid commit: " + "; ".join(problems))


def require_runner_ready() -> None:
    """What every runner checks before it starts. Tests call `require_frozen` and `anchor_problems` directly."""
    require_frozen()
    require_anchored()


def cache_is_frozen(manifest_path: Path = MANIFEST_PATH) -> bool:
    return "cache" in json.loads(manifest_path.read_text(encoding="utf-8"))


def _digest_files(grid_dir: Path, root: Path) -> Dict[str, str]:
    return {path.relative_to(root).as_posix(): _raw_sha(path) for path in sorted(grid_dir.rglob("*")) if path.is_file()}


def write_grid_digest(grid_dir: Path, digest_path: Path = GRID_DIGEST_PATH, root: Path = PROJECT_ROOT, tag: str = PRE_GRID_TAG) -> Path:
    """A sha256 of every grid file, to be committed before `aggregate` runs, because reports/ is not in git. The tag's
    SHA goes in too, so a tag moved later can be seen."""
    files = _digest_files(grid_dir, root)
    digest_path.write_text(json.dumps({"pre_grid_commit": tag_commit(root, tag), "n_files": len(files), "files": files}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return digest_path


def grid_digest_problems(grid_dir: Path, digest_path: Path = GRID_DIGEST_PATH, root: Path = PROJECT_ROOT, tag: str = PRE_GRID_TAG) -> List[str]:
    if not digest_path.exists():
        return [f"{digest_path.name} does not exist"]
    text = digest_path.read_bytes().replace(b"\r\n", b"\n")
    committed = _git(root, "show", f"HEAD:{digest_path.relative_to(root).as_posix()}")
    if committed.returncode != 0 or committed.stdout.replace(b"\r\n", b"\n") != text:
        return [f"{digest_path.name} is not committed as it stands"]
    digest = json.loads(text)
    problems = []
    if digest["pre_grid_commit"] != tag_commit(root, tag):
        problems.append(f"{tag} has moved since the digest was written")
    now = _digest_files(grid_dir, root)
    problems += [f"{name} differs from the digest" for name in sorted(set(now) | set(digest["files"])) if now.get(name) != digest["files"].get(name)]
    return problems


def require_grid_digest(grid_dir: Path) -> None:
    problems = grid_digest_problems(grid_dir)
    if problems:
        raise GridDigestProblem("; ".join(problems))


def write_manifest(base_commit: str, manifest_path: Optional[Path] = None) -> Path:
    path = manifest_path if manifest_path is not None else MANIFEST_PATH
    manifest = {"base_commit": base_commit, **input_manifest()}
    path.write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return path
