"""Read the display name of the stack's compute instance from its Terraform configuration (or state).

Used by .github/workflows/oci-vm-retry.yml so the workflow never hard-codes the VM's name. The names go to
--out (a file the workflow masks and keeps out of the log). stdout and stderr carry only a generic status line:
never the name, never a value from the configuration. The configuration is read in memory (no extraction), so a
hostile archive path cannot write anywhere.

Exit 0: exactly one instance, name found. Exit 2: not found or not resolvable (reason on stderr, generic).

The check is deliberately strict, because the workflow's promise is "never a second instance": the configuration
must hold exactly one `oci_core_instance`, with no count/for_each, and a display_name that is a literal or a
`var.x` with a value (stack variable first, then the variable's default). Anything else is refused, not guessed.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

_STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
_LITERAL = re.compile(r'^"((?:[^"\\]|\\.)*)"\s*(?:(?:#|//).*)?$')
_VAR_REF = re.compile(r'^(?:"\$\{\s*)?var\.([A-Za-z_][\w-]*)(?:\s*\}")?\s*(?:(?:#|//).*)?$')
_INSTANCE_OPEN = re.compile(r'^\s*resource\s+"oci_core_instance"\s+"[^"]+"\s*\{')
_VARIABLE_OPEN = re.compile(r'^\s*variable\s+"([^"]+)"\s*\{')
_ATTR = re.compile(r"^\s*([A-Za-z_][\w-]*)\s*=\s*(.*)$")


class Unresolved(Exception):
    """The name cannot be determined safely; the message is generic and safe to print."""


def _depth_delta(line: str) -> int:
    code = _STRING.sub('""', line)
    code = re.split(r"#|//", code, maxsplit=1)[0]
    return code.count("{") - code.count("}")


def _blocks(text: str, opener: re.Pattern[str]) -> list[tuple[re.Match[str], list[tuple[str, str]]]]:
    """Each matching block's (match, [(attribute, raw value)] at depth 1 of that block)."""
    found = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        match = opener.match(lines[i])
        if not match:
            i += 1
            continue
        depth = _depth_delta(lines[i])
        attrs: list[tuple[str, str]] = []
        i += 1
        while i < len(lines) and depth > 0:
            if depth == 1:
                attr = _ATTR.match(lines[i])
                if attr:
                    attrs.append((attr.group(1), attr.group(2).strip()))
            depth += _depth_delta(lines[i])
            i += 1
        found.append((match, attrs))
    return found


def _literal(raw: str) -> str | None:
    match = _LITERAL.match(raw)
    if match and "${" not in match.group(1):
        return match.group(1)
    return None


def _config_texts(config_zip: Path) -> list[str]:
    with zipfile.ZipFile(config_zip) as archive:
        return [
            archive.read(info).decode("utf-8", errors="replace")
            for info in archive.infolist()
            if info.filename.endswith(".tf") and not info.is_dir()
        ]


def names_from_config(config_zip: Path, stack_variables: dict[str, object]) -> list[str]:
    texts = _config_texts(config_zip)
    instances = [block for text in texts for block in _blocks(text, _INSTANCE_OPEN)]
    if not instances:
        raise Unresolved("the configuration has no oci_core_instance resource (modules are not followed)")
    if len(instances) != 1:
        raise Unresolved(f"the configuration has {len(instances)} oci_core_instance resources; expected exactly 1")
    attrs = dict(instances[0][1])
    if "for_each" in attrs or ("count" in attrs and attrs["count"] != "1"):
        raise Unresolved("the instance uses count/for_each; refusing to guess how many it creates")
    if "display_name" not in attrs:
        raise Unresolved("the instance has no display_name attribute")
    raw = attrs["display_name"]
    name = _literal(raw)
    if name is None:
        ref = _VAR_REF.match(raw)
        if not ref:
            raise Unresolved("display_name is neither a string literal nor a plain var.<name> reference")
        var = ref.group(1)
        value = stack_variables.get(var)
        if value is None:
            for text in texts:
                for match, var_attrs in _blocks(text, _VARIABLE_OPEN):
                    if match.group(1) == var:
                        default = dict(var_attrs).get("default")
                        value = _literal(default) if default is not None else None
        if not isinstance(value, str) or not value:
            raise Unresolved("display_name refers to a variable that has no value in the stack or as a default")
        name = value
    if not name:
        raise Unresolved("display_name is empty")
    return [name]


def names_from_state(state_json: Path) -> list[str]:
    state = json.loads(state_json.read_text(encoding="utf-8"))
    names = []
    for resource in state.get("resources", []):
        if resource.get("type") == "oci_core_instance" and resource.get("mode", "managed") == "managed":
            for instance in resource.get("instances", []):
                name = (instance.get("attributes") or {}).get("display_name")
                if name:
                    names.append(name)
    if len(names) != 1:
        raise Unresolved(f"the state holds {len(names)} instances; expected exactly 1")
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, required=True, help="the stack's Terraform configuration (zip)")
    parser.add_argument("--variables", type=Path, help="JSON object of the stack's variables")
    parser.add_argument("--state", type=Path, help="the stack's Terraform state (JSON); used only if the configuration is unresolvable")
    parser.add_argument("--out", type=Path, required=True, help="file that receives the name (never printed)")
    args = parser.parse_args(argv)

    variables: dict[str, object] = {}
    if args.variables and args.variables.is_file() and args.variables.stat().st_size:
        variables = json.loads(args.variables.read_text(encoding="utf-8")) or {}
    try:
        try:
            names = names_from_config(args.config, variables)
        except Unresolved as config_problem:
            if not (args.state and args.state.is_file() and args.state.stat().st_size):
                raise
            try:
                names = names_from_state(args.state)
            except (Unresolved, ValueError):
                raise config_problem from None
    except (Unresolved, zipfile.BadZipFile) as problem:
        reason = problem if isinstance(problem, Unresolved) else "the configuration download is not a zip archive"
        print(f"instance display name: not found ({reason})", file=sys.stderr)
        return 2
    args.out.write_text("\n".join(names), encoding="utf-8")
    print("instance display name: found")
    return 0


if __name__ == "__main__":
    sys.exit(main())
