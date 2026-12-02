"""matplotlib is the optional `plots` extra: nothing but `run.py evaluate` may need it. No market data needed."""
from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

import run

ROOT = Path(__file__).resolve().parents[1]


def _python(code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("module", ["run", "app.backend.main"])
def test_importing_does_not_load_matplotlib(module):
    if module == "app.backend.main":
        pytest.importorskip("fastapi")
    r = _python(f"import sys, {module}; sys.exit('matplotlib was imported' if 'matplotlib' in sys.modules else 0)")
    assert r.returncode == 0, r.stderr


def _hide_matplotlib(monkeypatch):
    for name in [m for m in sys.modules if m == "propbt.reporting.plots" or m.partition(".")[0] == "matplotlib"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "matplotlib", None)   # `import matplotlib` now raises ModuleNotFoundError


def test_evaluate_without_matplotlib_says_how_to_get_it_and_runs_nothing(monkeypatch):
    _hide_matplotlib(monkeypatch)

    def _must_not_run(*_args, **_kwargs):
        raise AssertionError("evaluate went on without matplotlib")

    for name in ("load_evaluate_config", "load_ohlcv", "run_walk_forward"):
        monkeypatch.setattr(run, name, _must_not_run)
    result = CliRunner().invoke(run.app, ["evaluate", "--config", "propbt/config/evaluate.yaml"])
    assert result.exit_code == 1, result.output
    assert "needs matplotlib" in result.output and "--extra plots" in result.output and ".[plots]" in result.output


def test_another_missing_module_is_not_reported_as_matplotlib(monkeypatch):
    monkeypatch.delitem(sys.modules, "propbt.reporting.plots", raising=False)
    monkeypatch.setitem(sys.modules, "propbt.sim.monte_carlo", None)
    with pytest.raises(ModuleNotFoundError, match="monte_carlo"):
        run._load_plot_saver()


def test_matplotlib_is_an_extra_not_a_base_dependency():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras = project["optional-dependencies"]
    assert not any(d.startswith("matplotlib") for d in project["dependencies"] + extras["viz"])
    assert any(d.startswith("matplotlib") for d in extras["plots"])
    assert set(extras["plots"]) <= set(extras["dev"])
