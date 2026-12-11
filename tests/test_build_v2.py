"""propbt/data/build_v2.py on two made-up contracts per root: the manifest is written only when every check passes,
version 1 is only read, and the report's helpers. No market data."""
from __future__ import annotations

import datetime as dt
import json
import sys
import types

import pandas as pd
import pytest

from propbt.data import build_v2, rolls, versions
from propbt.research.data_v2_tv import differing_contract_days, tradingview_switch

D = dt.date
DAYS = [D(2025, 3, d) for d in (17, 18, 19, 20, 21, 24)]
LAST_OLD_BAR = pd.Timestamp("2025-03-21 13:29", tz="UTC")       # expiry Friday, 09:29 ET


def _session(day: dt.date) -> pd.DatetimeIndex:
    return pd.date_range(rolls.open_of(day), rolls.open_of(day) + pd.Timedelta(hours=23), freq="1min",
                         inclusive="left", name="ts_event")


def _bars(price: float, volumes: dict) -> pd.DataFrame:
    frames = []
    for day, volume in volumes.items():
        index = _session(day)
        frame = pd.DataFrame({"open": price, "high": price, "low": price, "close": price}, index=index)
        frame["volume"] = pd.array([volume] * len(index), dtype="uint64")
        frames.append(frame)
    return pd.concat(frames)


@pytest.fixture()
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_DATA_DIR", str(tmp_path / "data"))
    for root in versions.V2_ROOTS:
        old = _bars(100.0, {d: 10 if d == DAYS[0] else 5 for d in DAYS[:5]}).loc[:LAST_OLD_BAR]
        new = _bars(130.0, {d: 5 if d == DAYS[0] else 10 for d in DAYS})
        folder = tmp_path / "data" / "contracts" / root
        folder.mkdir(parents=True)
        old.to_parquet(folder / f"{root}H5.parquet")
        new.to_parquet(folder / f"{root}M5.parquet")
        contracts = rolls.load_contracts_dir(folder)
        rolls.stitch_hold_to_expiry(contracts).to_parquet(tmp_path / "data" / f"{root}_1m.parquet")
    (tmp_path / "data" / "contracts" / build_v2.CONDITION_FILE).write_text(json.dumps({"days": [
        {"date": "2025-03-18", "condition": "degraded"}, {"date": "2025-03-19", "condition": "available"}]}))
    return tmp_path


def _build(data, export=None):
    return build_v2.build(export, "UTC", report_path=data / "report.md", calendar_path=data / "calendar.yaml",
                          days_path=data / "data_days.yaml")


def test_without_the_tradingview_check_there_is_no_manifest(data):
    v1 = (data / "data" / "MNQ_1m.parquet").read_bytes()
    assert _build(data) is False
    assert not versions.v2_ready()
    assert (data / "data" / "MNQ_1m.parquet").read_bytes() == v1
    report = (data / "report.md").read_text(encoding="utf-8")
    assert "FAILED: check 6" in report
    for n in "12345":
        assert f"| {n}. " in report
    assert report.count("| pass |") == 5
    assert "| Tue 2025-03-18 | out of sample | MNQ | 1380 / 1380 |" in report
    assert "signal day for MNQM5" in report


def test_the_manifest_is_written_when_every_check_passes_and_removed_when_one_stops_passing(data, monkeypatch):
    verdict = {"passed": True}
    stub = types.ModuleType("propbt.research.data_v2_tv")
    stub.check_tradingview = lambda *args: (verdict["passed"], ["stub"], {})
    monkeypatch.setitem(sys.modules, "propbt.research.data_v2_tv", stub)
    assert _build(data, export=data / "export.xlsx") is True
    manifest = json.loads((versions.v2_dir() / versions.MANIFEST).read_text())
    assert manifest["data_version"] == 2 and all(manifest["checks"].values())
    assert set(manifest["sources"]["MNQ"]) == {"MNQH5", "MNQM5"}
    calendar = rolls.read_calendar(data / "calendar.yaml")["MNQ"]
    assert calendar[1] == rolls.Segment("MNQM5", D(2025, 3, 19))    # overtaken on the 18th
    v2 = pd.read_parquet(versions.data_paths(2)["MNQ"])
    assert set(v2.loc[: rolls.open_of(D(2025, 3, 19)) - pd.Timedelta(minutes=1), "close"]) == {100.0}
    assert set(v2.loc[rolls.open_of(D(2025, 3, 19)):, "close"]) == {130.0}

    verdict["passed"] = False
    assert _build(data, export=data / "export.xlsx") is False
    assert not versions.v2_ready()


def test_a_lockbox_date_gets_counts_and_gaps_but_no_volume_figure(data, monkeypatch):
    monkeypatch.setattr(build_v2, "LOCKBOX_FIRST_DAY", D(2025, 3, 18))
    _build(data)
    report = (data / "report.md").read_text(encoding="utf-8")
    row = next(line for line in report.splitlines() if line.startswith("| Tue 2025-03-18 | lockbox | MNQ |"))
    assert row.endswith("| - | - |") and "1380 / 1380" in row
    assert "next/current volume" not in report
    assert "the trading day before the switch to MNQM5" in report


def test_a_download_that_does_not_reproduce_version_1_builds_nothing(data):
    path = data / "data" / "MNQ_1m.parquet"
    pd.read_parquet(path).iloc[1:].to_parquet(path)
    with pytest.raises(SystemExit, match="nothing was built"):
        _build(data)
    assert not versions.v2_dir().exists() and not (data / "calendar.yaml").exists()


def test_the_holidays_that_shorten_a_session():
    names = {d: build_v2.holiday_name(d) for d in (
        D(2021, 12, 24), D(2022, 6, 20), D(2023, 4, 7), D(2024, 7, 3), D(2025, 1, 9), D(2025, 11, 28), D(2026, 7, 3))}
    assert all(names.values()), names
    assert build_v2.holiday_name(D(2021, 12, 31)) is None      # a Saturday New Year is not moved to the Friday
    assert build_v2.holiday_name(D(2025, 9, 17)) is None


def test_a_long_gap_is_found_and_an_early_close_is_not():
    full = _bars(1.0, {DAYS[0]: 1, DAYS[1]: 1})
    holed = full.drop(full.index[100:200])                              # 100 minutes inside the first day
    assert build_v2.long_gaps(holed) == {}                              # the first day of a series is not judged
    holed = full.drop(full.index[1380 + 100:1380 + 200])
    assert build_v2.long_gaps(holed) == {DAYS[1]: 100}
    assert build_v2.long_gaps(full.iloc[:-600]) == {}                   # stops early: nothing follows that day
    assert build_v2.long_gaps(full.drop(full.index[1380:1380 + 90])) == {DAYS[1]: 90}      # a late open


def test_tradingview_switches_on_the_tuesday_of_expiry_week_except_june_2024():
    assert tradingview_switch((2023, 12)) == D(2023, 12, 12)
    assert tradingview_switch((2024, 6)) == D(2024, 6, 17)


def test_the_exception_days_are_those_on_different_contracts():
    contracts = [rolls.Contract("MNQZ3", _bars(1.0, {D(2023, 12, 11): 1})),
                 rolls.Contract("MNQH4", _bars(1.0, {D(2023, 12, 11): 1}))]
    calendar = [rolls.Segment("MNQZ3", D(2023, 9, 12)), rolls.Segment("MNQH4", D(2023, 12, 13))]
    assert differing_contract_days(calendar, contracts) == [D(2023, 12, 12)]
