"""A logged idea: the `screen` block under an idea's entry in EXPERIMENT_LOG.md, and the checks that it was logged
before it is run.

An idea's entry is the `### <ID> — ...` section (its `####` subsections included). It holds exactly one block:

    ```screen
    id: A2
    strategy: a2                  # a key in registry.py
    purpose: screen               # or cross-check: never changes the idea's stage-1 verdict
    instruments: [MNQ]
    data_version: 2
    contracts: 1
    kill: {min_trades: 200, min_pf: 1.15, max_best_year_share: 0.5}
    params_hash: 0123456789ab     # the strategy's hash at logging time
    chain: {...}                  # optional: the Eval Lab grid, fixed before the screen result exists
    note: free text               # optional
    ```

The screen runs only if the block is the same in the working file and in the current branch's HEAD (so it was
committed first), its `params_hash` is the strategy's hash now (so the strategy was not changed since), the
instrument is listed, and the entry has no native-screen result for that instrument yet. The result goes in as a new
`####` subsection at the end of the entry; nothing already in the file is changed.
"""
from __future__ import annotations

import dataclasses
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml

from propbt.config import PROJECT_ROOT

LOG_PATH = PROJECT_ROOT / "EXPERIMENT_LOG.md"
PURPOSES = ("screen", "cross-check")
_KEYS = {"id", "strategy", "purpose", "instruments", "data_version", "contracts", "kill", "params_hash", "chain",
         "note"}
_KILL_KEYS = {"min_trades", "min_pf", "max_best_year_share"}
_HEADING = re.compile(r"^### (?P<id>[A-Z][A-Z0-9]*) — ", re.MULTILINE)
_BLOCK = re.compile(r"^```screen[ \t]*\r?\n(?P<body>.*?)^```[ \t]*\r?$", re.MULTILINE | re.DOTALL)


class ScreenRefused(Exception):
    """The screen was asked to run something it will not run; the message says why."""


@dataclasses.dataclass(frozen=True)
class Kill:
    min_trades: int
    min_pf: float
    max_best_year_share: float


@dataclasses.dataclass(frozen=True)
class Idea:
    id: str
    strategy: str
    purpose: str
    instruments: tuple[str, ...]
    data_version: int
    contracts: int
    kill: Kill
    params_hash: str
    chain: dict[str, Any] | None
    note: str | None
    block: str     # the block's text exactly as written, line endings normalised


@dataclasses.dataclass(frozen=True)
class Section:
    id: str
    start: int     # character offsets into the file text
    end: int
    text: str


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def _headings(text: str) -> list[tuple[int, int, str]]:
    """(offset, level, line) of every Markdown heading outside a fenced block."""
    found: list[tuple[int, int, str]] = []
    position, fenced = 0, False
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and (match := re.match(r"(#{1,6}) ", line)):
            found.append((position, len(match.group(1)), line))
        position += len(line)
    return found


def sections(text: str) -> list[Section]:
    """Every `### <ID> — ...` section, up to the next heading of level 1 to 3."""
    out: list[Section] = []
    heads = _headings(text)
    for i, (start, level, line) in enumerate(heads):
        match = _HEADING.match(line)
        if level != 3 or match is None:
            continue
        end = next((offset for offset, lvl, _ in heads[i + 1:] if lvl <= 3), len(text))
        out.append(Section(match.group("id"), start, end, text[start:end]))
    return out


def _parse(section: Section) -> Idea | None:
    found = list(_BLOCK.finditer(section.text))
    if not found:
        return None
    if len(found) > 1:
        raise ScreenRefused(f"{section.id}: the entry holds {len(found)} screen blocks; it must hold exactly one")
    body = found[0].group("body").replace("\r\n", "\n")
    try:
        raw = yaml.safe_load(body)
    except yaml.YAMLError as error:
        raise ScreenRefused(f"{section.id}: the screen block is not valid YAML ({error})") from error
    if not isinstance(raw, dict):
        raise ScreenRefused(f"{section.id}: the screen block must be a mapping")
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        raise ScreenRefused(f"{section.id}: unknown keys in the screen block: {unknown}")
    missing = sorted(_KEYS - {"chain", "note"} - set(raw))
    if missing:
        raise ScreenRefused(f"{section.id}: the screen block lacks {missing}")
    if raw["id"] != section.id:
        raise ScreenRefused(f"the block says id {raw['id']!r} under the entry for {section.id}")
    if raw["purpose"] not in PURPOSES:
        raise ScreenRefused(f"{section.id}: purpose must be one of {PURPOSES}, not {raw['purpose']!r}")
    kill = raw["kill"]
    if not isinstance(kill, dict) or set(kill) != _KILL_KEYS:
        raise ScreenRefused(f"{section.id}: kill must hold exactly {sorted(_KILL_KEYS)}")
    instruments = raw["instruments"]
    if not isinstance(instruments, list) or not instruments or not all(isinstance(i, str) for i in instruments):
        raise ScreenRefused(f"{section.id}: instruments must be a non-empty list of names")
    if raw["contracts"] != 1:
        raise ScreenRefused(f"{section.id}: the screen runs 1 contract, not {raw['contracts']!r}")
    chain = raw.get("chain")
    if chain is not None and not isinstance(chain, dict):
        raise ScreenRefused(f"{section.id}: chain must be a grid spec mapping")
    try:
        return Idea(
            id=str(raw["id"]), strategy=str(raw["strategy"]), purpose=raw["purpose"], instruments=tuple(instruments),
            data_version=int(raw["data_version"]), contracts=1,
            kill=Kill(int(kill["min_trades"]), float(kill["min_pf"]), float(kill["max_best_year_share"])),
            params_hash=str(raw["params_hash"]), chain=chain, note=raw.get("note"), block=body,
        )
    except (TypeError, ValueError) as error:
        raise ScreenRefused(f"{section.id}: a value in the screen block has the wrong type ({error})") from error


def ideas(text: str) -> list[Idea]:
    return [idea for s in sections(text) if (idea := _parse(s)) is not None]


def find(selector: str, log_path: Path = LOG_PATH) -> Idea:
    """The one idea whose strategy or id is `selector` (case ignored)."""
    wanted = selector.lower()
    matches = [i for i in ideas(_read(log_path)) if wanted in (i.strategy.lower(), i.id.lower())]
    if not matches:
        raise ScreenRefused(f"no idea {selector!r} has a screen block in {log_path.name}: log the idea first")
    if len(matches) > 1:
        raise ScreenRefused(f"{selector!r} matches several ideas: {[i.id for i in matches]}")
    return matches[0]


def _committed_text(log_path: Path) -> str:
    done = subprocess.run(
        ["git", "show", f"HEAD:./{log_path.name}"], cwd=log_path.parent, capture_output=True, text=True,
        encoding="utf-8", check=False,
    )
    if done.returncode != 0:
        raise ScreenRefused(f"{log_path.name} is not committed in this branch's HEAD ({done.stderr.strip()[:200]})")
    return done.stdout


def head(log_path: Path = LOG_PATH) -> str:
    done = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=log_path.parent, capture_output=True, text=True,
                          check=False)
    return done.stdout.strip() if done.returncode == 0 else "unknown"


def check_committed(idea: Idea, log_path: Path = LOG_PATH) -> None:
    """The block in HEAD must be the block in the working file, character for character."""
    try:
        committed = next((i for i in ideas(_committed_text(log_path).replace("\r\n", "\n")) if i.id == idea.id), None)
    except ScreenRefused as refused:
        raise ScreenRefused(f"{idea.id}: cannot show that the idea was logged first: {refused}") from refused
    if committed is None:
        raise ScreenRefused(f"{idea.id}: its screen block is not in the committed log; commit the entry first")
    if committed.block != idea.block:
        raise ScreenRefused(f"{idea.id}: its screen block differs from the committed one; commit the change first")


SCREEN_KIND = "native screen"


def result_heading(idea_id: str, instrument: str, kind: str = SCREEN_KIND) -> str:
    return f"#### {idea_id} {kind} — {instrument} — "


def has_result(idea: Idea, instrument: str, log_path: Path = LOG_PATH, kind: str = SCREEN_KIND) -> bool:
    prefix = result_heading(idea.id, instrument, kind)
    section = next(s for s in sections(_read(log_path)) if s.id == idea.id)
    return any(line.startswith(prefix) for line in section.text.splitlines())


def append_result(idea: Idea, instrument: str, block: str, log_path: Path = LOG_PATH, kind: str = SCREEN_KIND) -> None:
    """Add `block` (a `####` subsection) at the end of the idea's entry. Nothing else in the file moves."""
    if has_result(idea, instrument, log_path, kind):
        raise ScreenRefused(f"{idea.id} already has its {kind} result for {instrument}")
    text = _read(log_path)
    newline = "\r\n" if "\r\n" in text else "\n"
    section = next(s for s in sections(text) if s.id == idea.id)
    entry = section.text.rstrip()
    gap = section.text[len(entry):]
    addition = newline + newline + block.strip("\n").replace("\r\n", "\n").replace("\n", newline) + newline
    tail = gap.removeprefix(newline)
    if not tail and text[section.end:]:
        tail = newline
    new = text[:section.start] + entry + addition + tail + text[section.end:]
    tmp = log_path.with_suffix(f".{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(new)
    tmp.replace(log_path)
