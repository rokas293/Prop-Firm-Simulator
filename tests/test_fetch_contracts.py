"""scripts/fetch_contracts.py: which contracts and windows it asks for, and that it cannot spend money without
being told to. A fake client stands in for Databento; the package itself is not needed."""
from __future__ import annotations

import datetime as dt
import importlib.util
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from propbt.config import PROJECT_ROOT

_SPEC = importlib.util.spec_from_file_location("fetch_contracts", PROJECT_ROOT / "scripts" / "fetch_contracts.py")
fetch = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = fetch    # dataclasses looks the module up by name
_SPEC.loader.exec_module(fetch)

RANGE = ["--start", "2021-07-16", "--end", "2022-01-01", "--root", "MNQ"]


class FakeClient:
    def __init__(self):
        self.priced: list[dict] = []
        self.fetched: list[dict] = []
        self.metadata = self
        self.timeseries = self

    def get_cost(self, **query):
        self.priced.append(query)
        return 0.25

    def get_range(self, path: Path, **query):
        self.fetched.append(query)
        path.write_bytes(b"dbn")


def _frame(_path=None):
    index = pd.DatetimeIndex(["2021-07-16 00:01", "2021-07-16 00:00"], tz="UTC", name="ts_event")
    return pd.DataFrame(
        {"instrument_id": [1, 1], "open": [2.0, 1.0], "high": [2.0, 1.0], "low": [2.0, 1.0], "close": [2.0, 1.0],
         "volume": np.array([7, 5], dtype="uint64"), "symbol": ["MNQU1"] * 2},
        index=index,
    )


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setenv(fetch.KEY_ENV, "not-a-real-key")


def test_contracts_are_the_quarterlies_front_at_some_point_in_the_range():
    got = fetch.plan_requests("MNQ", dt.date(2021, 7, 16), dt.date(2026, 7, 16))
    assert [r.symbol for r in got][:6] == ["MNQU1", "MNQZ1", "MNQH2", "MNQM2", "MNQU2", "MNQZ2"]
    assert got[-1].symbol == "MNQU6" and len(got) == 21
    assert got[0].start == dt.date(2021, 7, 16) and got[-1].end == dt.date(2026, 7, 16)


def test_each_window_overlaps_the_contract_before_and_ends_after_its_own_expiry():
    got = fetch.plan_requests("MES", dt.date(2021, 7, 16), dt.date(2026, 7, 16))
    for previous, request in itertools.pairwise(got):
        assert request.start == previous.expiry - dt.timedelta(days=fetch.LEAD_DAYS)
        assert request.start < previous.end
    assert all(r.end == r.expiry + dt.timedelta(days=1) for r in got[:-1])


def test_by_default_only_the_cost_is_asked_for(key, tmp_path, capsys):
    client = FakeClient()
    assert fetch.main([*RANGE, "--out", str(tmp_path)], client=client, confirm=pytest.fail) == 0
    assert client.priced and not client.fetched and not list(tmp_path.iterdir())
    shown = capsys.readouterr().out
    assert "3 contracts, total $0.7500" in shown and "Nothing downloaded" in shown and "not-a-real-key" not in shown
    assert client.priced[0] == {
        "dataset": "GLBX.MDP3", "schema": "ohlcv-1m", "symbols": ["MNQU1"], "stype_in": "raw_symbol",
        "start": "2021-07-16", "end": "2021-09-18",
    }


@pytest.mark.parametrize("answer", ["", "y", "no"])
def test_download_needs_a_typed_yes(key, tmp_path, answer):
    client = FakeClient()
    assert fetch.main([*RANGE, "--out", str(tmp_path), "--download"], client=client, confirm=lambda _: answer) == 1
    assert not client.fetched


def test_download_without_a_terminal_downloads_nothing(key, tmp_path):
    def closed_stdin(_):
        raise EOFError

    client = FakeClient()
    assert fetch.main([*RANGE, "--out", str(tmp_path), "--download"], client=client, confirm=closed_stdin) == 1
    assert not client.fetched


def test_without_the_key_nothing_is_asked(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv(fetch.KEY_ENV, raising=False)
    client = FakeClient()
    assert fetch.main([*RANGE, "--out", str(tmp_path)], client=client) == 2
    assert not client.priced and fetch.KEY_ENV in capsys.readouterr().err


def test_a_download_writes_loader_shaped_bars_and_is_not_repeated(tmp_path):
    client = FakeClient()
    request = fetch.plan_requests("MNQ", dt.date(2021, 7, 16), dt.date(2021, 8, 1))[0]
    assert fetch.download(client, request, tmp_path, read=_frame) == 2

    bars = pd.read_parquet(request.parquet_path(tmp_path))
    assert list(bars.columns) == ["open", "high", "low", "close", "volume"] and bars.index.name == "ts_event"
    assert str(bars.index.tz) == "UTC" and bars.index.is_monotonic_increasing and str(bars.volume.dtype) == "uint64"
    assert request.raw_path(tmp_path).read_bytes() == b"dbn"

    assert fetch.costs(client, [request], tmp_path) == [0.0] and not client.priced
    fetch.download(client, request, tmp_path, read=_frame)
    assert len(client.fetched) == 1


def test_a_failed_download_leaves_no_file_that_would_count_as_done(tmp_path):
    class Broken(FakeClient):
        def get_range(self, path, **query):
            path.write_bytes(b"half")
            raise ConnectionError("dropped")

    request = fetch.plan_requests("MNQ", dt.date(2021, 7, 16), dt.date(2021, 8, 1))[0]
    with pytest.raises(ConnectionError):
        fetch.download(Broken(), request, tmp_path, read=_frame)
    assert not request.raw_path(tmp_path).exists()


def test_two_instruments_under_one_symbol_are_refused():
    frame = _frame()
    with pytest.raises(ValueError, match="duplicate timestamps"):
        fetch.to_bars(pd.concat([frame, frame]), "MNQU1")
