"""The Eval Lab's registry, grid, keys, storage, workers and data guard. No market data."""
from __future__ import annotations

import numpy as np
import pytest

from propbt.config import PROJECT_ROOT
from propbt.eval_lab import store, workers
from propbt.eval_lab.grid import GridSpec, configs, validate
from propbt.eval_lab.run import sizes
from propbt.eval_lab.strategies import SIGNAL_DTYPES, get_strategy, signal_arrays
from propbt.research.pass_lab.grid import all_configs


def _a1_spec(**changes) -> GridSpec:
    values = {"strategy": "a1", "symbol": "MNQ", "data_version": 2, "risk_usd": (250, 500, 750, 1000, 1500),
              "target_r": (1.0, 1.5, 2.0, 3.0), "dll_on": (True, False), "consistency": (0.5, 0.55)}
    return GridSpec(**{**values, **changes})


def test_a_signal_column_nobody_filled_takes_its_default_whether_or_not_the_recorder_listed_it():
    """A1 starts every column as an empty list, SessionOpen lists only its own: both give `tp_points` one NaN per
    signal ("let the config's target_r say"), never an array of another length."""
    listed = {name: [] for name in SIGNAL_DTYPES}
    unlisted: dict[str, list] = {}
    for rows in (listed, unlisted):
        rows["ts_ns"] = [10, 20, 30]
        out = signal_arrays(rows)
        assert len(out["tp_points"]) == 3 and np.isnan(out["tp_points"]).all()
        assert out["ts_ns"].tolist() == [10, 20, 30]
    given = signal_arrays({**listed, "ts_ns": [10], "tp_points": [2.5]})
    assert given["tp_points"].tolist() == [2.5]
    assert len(signal_arrays({})["tp_points"]) == 0


def test_dimensions_a_strategy_cannot_use_are_collapsed():
    spec = validate(_a1_spec(max_trades=(1, 2), profit_stop=(None, 1500.0), session_arm=("ny_only",)), get_strategy("a1"))
    assert spec.max_trades == spec.profit_stop == spec.session_arm == ()
    assert len(configs(spec)) == 80
    assert configs(spec)[0].id == "r250_t1_dllon_c50"


def test_session_opens_config_ids_are_e2s():
    spec = validate(GridSpec(
        strategy="session_open", symbol="MNQ", data_version=1, risk_usd=(250, 500, 750, 1000, 1500),
        target_r=(1.0, 1.5, 2.0, 3.0), max_trades=(1, 2), profit_stop=(None, 1500.0), dll_on=(True, False),
        consistency=(0.5, 0.55), session_arm=("first_signal", "ny_only"),
    ), get_strategy("session_open"))
    assert [c.id for c in configs(spec)] == [c.id for c in all_configs()]


@pytest.mark.parametrize("changes, message", [
    ({"seeds": 19}, "seeds"),
    ({"contracts": (1,)}, "swept on risk_usd"),
    ({"risk_usd": ()}, "at least one"),
    ({"target_r": (0,)}, "positive"),
    ({"consistency": (0.6,)}, "consistency"),
    ({"risk_usd": tuple(range(1, 500))}, "cap"),
])
def test_specs_that_are_refused(changes, message):
    with pytest.raises(ValueError, match=message):
        validate(_a1_spec(**changes), get_strategy("a1"))


def test_an_unknown_spec_key_or_strategy_is_refused():
    with pytest.raises(ValueError, match="unknown spec keys"):
        GridSpec.from_dict({"strategy": "a1", "symbol": "MNQ", "data_version": 2, "risk": [1]})
    with pytest.raises(KeyError):
        get_strategy("nope")


def test_each_strategy_keeps_its_own_floor_rule():
    spec = validate(_a1_spec(), get_strategy("a1"))
    config = configs(spec)[0]                          # $250
    sl = np.array([200.0, 100.0, 1.0])                  # $400, $200 and $2 a micro
    a1, a1_cap, a1_floor = sizes(get_strategy("a1"), config, sl, 2.0, 50)
    assert list(a1) == [0, 1, 50] and list(a1_cap) == [False, False, True] and not a1_floor.any()
    open_, _, floor = sizes(get_strategy("session_open"), config, sl, 2.0, 50)
    assert list(open_) == [1, 1, 50] and list(floor) == [True, False, False]


def test_a1_target_is_the_strategys_own_tick_rounding():
    from propbt.config import load_contracts
    from propbt.engine.events import Side
    from propbt.strategy.opening_range import OpeningRangeBreakout

    spec = load_contracts()["MNQ"]
    strategy = get_strategy("a1")
    real = OpeningRangeBreakout(strategy.config, spec)
    for high, low, r in ((100.25, 100.0, 1.5), (20000.0, 19876.75, 1.0), (50.75, 40.0, 3.0), (10.0, 9.25, 1.5)):
        real.high, real.low, real.config = high, low, __import__("dataclasses").replace(strategy.config, target_r=r)
        ours = strategy.tp_points(np.array([high - low]), r, spec.tick_size)[0]
        assert real._target(Side.LONG, high) == high + ours
        assert real._target(Side.SHORT, low) == low - ours


def test_every_part_of_the_key_gives_a_different_job_directory():
    a1 = get_strategy("a1")
    base = validate(_a1_spec(), a1)
    directory = store.job_dir(a1, base, 3)
    others = [
        store.job_dir(a1, validate(_a1_spec(data_version=1), a1), 3),
        store.job_dir(a1, validate(_a1_spec(symbol="MES"), a1), 3),
        store.job_dir(a1, validate(_a1_spec(risk_usd=(250,)), a1), 3),
        store.job_dir(a1, base, 4),
    ]
    assert len({directory, *others}) == 5
    assert store.sim_hash(a1) in directory.name


def test_a_write_once_file_is_never_replaced(tmp_path):
    path = tmp_path / "prereg.json"
    store.write_once(path, {"grid": [1], "created": "a"}, ignore=("created",))
    assert store.write_once(path, {"grid": [1], "created": "b"}, ignore=("created",))["created"] == "a"
    with pytest.raises(store.NotOverwritten):
        store.write_once(path, {"grid": [2], "created": "a"}, ignore=("created",))


@pytest.mark.parametrize("available, cores, expected", [
    (16e9, 12, 11), (8e9, 12, 5), (1.5e9, 12, 1), (0.2e9, 12, 1), (16e9, 4, 3),
])
def test_worker_count_follows_free_memory_and_cores(available, cores, expected):
    assert workers.worker_count(int(1e9), int(available), cores) == expected
    assert workers.worker_count(int(1e9), int(available), cores, limit=2) == min(expected, 2)


def test_only_the_guard_reads_bar_files():
    forbidden = ("load_ohlcv", "read_parquet", "ParquetFile", "load_data_paths", "np.load", "pyarrow", "duckdb",
                 "polars")
    files = list((PROJECT_ROOT / "propbt" / "eval_lab").rglob("*.py"))
    assert any(path.name == "cache.py" for path in files)
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert not any(word in text for word in forbidden), path.name
