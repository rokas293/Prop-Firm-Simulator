"""scripts/oci_instance_name.py reads the VM's name from the stack's Terraform and never prints it. No market data needed."""
from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("oci_instance_name", ROOT / "scripts" / "oci_instance_name.py")
oci_instance_name = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oci_instance_name)

SECRET_NAME = "zz-secret-vm-name"

LITERAL_TF = f"""
resource "oci_core_instance" "vm" {{
  availability_domain = data.oci_identity_availability_domain.ad.name
  display_name        = "{SECRET_NAME}"   # a comment
  shape               = "VM.Standard.A1.Flex"
  create_vnic_details {{
    display_name = "nic-name-must-not-be-picked"
  }}
  shape_config {{
    ocpus = 4
  }}
}}
"""

VAR_TF = """
variable "vm_name" {
  type    = string
  default = "from-default"
}
resource "oci_core_instance" "vm" {
  display_name = var.vm_name
  count        = 1
  create_vnic_details {
    display_name = "nic"
  }
}
"""


def _zip(tmp_path: Path, files: dict[str, str]) -> Path:
    path = tmp_path / "config.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return path


def _run(tmp_path, files, variables=None, state=None, capsys=None):
    args = ["--config", str(_zip(tmp_path, files)), "--out", str(tmp_path / "name.txt")]
    if variables is not None:
        (tmp_path / "vars.json").write_text(json.dumps(variables), encoding="utf-8")
        args += ["--variables", str(tmp_path / "vars.json")]
    if state is not None:
        (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
        args += ["--state", str(tmp_path / "state.json")]
    code = oci_instance_name.main(args)
    out = (tmp_path / "name.txt").read_text(encoding="utf-8") if (tmp_path / "name.txt").exists() else None
    return code, out


def test_literal_display_name_is_found_and_the_nic_name_is_not_confused_with_it(tmp_path):
    code, out = _run(tmp_path, {"top/main.tf": LITERAL_TF})
    assert (code, out) == (0, SECRET_NAME)


def test_the_name_is_never_printed(tmp_path, capsys):
    _run(tmp_path, {"main.tf": LITERAL_TF})
    captured = capsys.readouterr()
    assert SECRET_NAME not in captured.out + captured.err
    assert captured.out.strip() == "instance display name: found"


def test_variable_uses_the_stack_value_over_the_default(tmp_path):
    code, out = _run(tmp_path, {"main.tf": VAR_TF}, variables={"vm_name": "from-stack"})
    assert (code, out) == (0, "from-stack")


def test_variable_falls_back_to_the_default(tmp_path):
    code, out = _run(tmp_path, {"main.tf": VAR_TF, "other.txt": "ignored"}, variables={})
    assert (code, out) == (0, "from-default")


def test_variable_in_a_string_interpolation_is_resolved(tmp_path):
    tf = VAR_TF.replace("= var.vm_name", '= "${var.vm_name}"')
    assert _run(tmp_path, {"main.tf": tf}, variables={"vm_name": "x1"}) == (0, "x1")


@pytest.mark.parametrize(
    "tf",
    [
        "# nothing here\n",
        LITERAL_TF + LITERAL_TF.replace('"vm"', '"vm2"'),   # a second instance
        LITERAL_TF.replace("shape  ", "count = 2\n  shape  "),   # count other than 1
        LITERAL_TF.replace("shape  ", "for_each = var.x\n  shape  "),
        LITERAL_TF.replace(f'"{SECRET_NAME}"', 'format("%s-1", var.p)'),   # not a literal or a var
        LITERAL_TF.replace(f'"{SECRET_NAME}"', "var.unset"),   # variable without a value
        LITERAL_TF.replace(f'"{SECRET_NAME}"', '"a-${var.p}"'),   # interpolation inside a longer string
    ],
)
def test_anything_ambiguous_is_refused_not_guessed(tmp_path, tf):
    code, out = _run(tmp_path, {"main.tf": tf}, variables={})
    assert code == 2
    assert out is None


def test_state_is_a_fallback_only_when_the_configuration_cannot_be_resolved(tmp_path):
    state = {"resources": [{"mode": "managed", "type": "oci_core_instance", "instances": [{"attributes": {"display_name": "from-state"}}]}]}
    unresolved = LITERAL_TF.replace(f'"{SECRET_NAME}"', "var.unset")
    assert _run(tmp_path, {"main.tf": unresolved}, variables={}, state=state) == (0, "from-state")
    assert _run(tmp_path, {"main.tf": LITERAL_TF}, variables={}, state=state) == (0, SECRET_NAME)


def test_not_a_zip_is_refused(tmp_path):
    bad = tmp_path / "config.zip"
    bad.write_bytes(b"not a zip")
    assert oci_instance_name.main(["--config", str(bad), "--out", str(tmp_path / "n.txt")]) == 2
