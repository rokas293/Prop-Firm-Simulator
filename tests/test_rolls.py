"""Data version 2 (#47) on made-up contracts: the volume roll calendar, the stitched series, the trading-day
boundaries around DST and the halt, and which data version is served. No market data."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from propbt.data import rolls, versions
from tests.conftest import make_ohlcv

D = dt.date


def _bars(rows) -> pd.DataFrame:
    """rows: (UTC time, price, volume)."""
    times, prices, volumes = zip(*rows)
    return make_ohlcv(list(times), prices, prices, prices, prices, volumes)


def _contract(symbol: str, volumes: dict, price: float = 100.0, hour: int = 15) -> rolls.Contract:
    return rolls.Contract(symbol, _bars([(f"{day} {hour:02d}:00", price, v) for day, v in volumes.items()]))


WEEK = ["2025-03-10", "2025-03-11", "2025-03-12", "2025-03-13", "2025-03-14"]


def _pair(old_volume, new_volume, days=WEEK):
    return [_contract("MNQH5", dict(zip(days, old_volume)), price=100.0),
            _contract("MNQM5", dict(zip(days, new_volume)), price=130.0)]


def test_the_switch_is_the_day_after_the_next_contract_traded_more():
    contracts = _pair([100, 90, 40, 80, 5], [10, 50, 120, 60, 200])
    calendar = rolls.volume_calendar(contracts)
    # it overtakes on the 12th; that is only known once the 12th is over, so the 13th is the first day on it
    assert calendar == [rolls.Segment("MNQH5", D(2025, 3, 10)), rolls.Segment("MNQM5", D(2025, 3, 13))]
    series = rolls.stitch(contracts, calendar)
    assert list(series["close"]) == [100.0, 100.0, 100.0, 130.0, 130.0]     # no switch back on the 13th


def test_a_tie_does_not_roll():
    calendar = rolls.volume_calendar(_pair([100, 50, 40, 8, 5], [10, 50, 120, 60, 200]))
    assert calendar[1].first_trading_day == D(2025, 3, 13)


def test_a_roll_is_never_forced():
    contracts = _pair([100, 90, 80], [10, 20, 30], days=WEEK[:3])
    contracts[1] = _contract("MNQM5", {**dict(zip(WEEK[:3], [10, 20, 30])), "2025-03-24": 500})
    with pytest.raises(rolls.RollError, match="never traded more|only after it expired"):
        rolls.volume_calendar(contracts)


def test_data_that_ends_before_the_roll_stays_on_the_old_contract():
    calendar = rolls.volume_calendar(_pair([100, 90, 80], [10, 20, 30], days=WEEK[:3]))
    assert [s.symbol for s in calendar] == ["MNQH5"]


@pytest.mark.parametrize("utc, day", [
    ("2025-03-09 22:00", D(2025, 3, 10)),     # Sunday 18:00 ET on the day clocks went forward
    ("2025-03-10 20:59", D(2025, 3, 10)),     # Monday 16:59 ET
    ("2025-03-10 22:00", D(2025, 3, 11)),     # Monday 18:00 ET: the next trading day
    ("2025-11-02 23:00", D(2025, 11, 3)),     # Sunday 18:00 ET on the day clocks went back
    ("2025-11-03 21:59", D(2025, 11, 3)),
])
def test_trading_dates_follow_new_york_wall_clock(utc, day):
    assert rolls.trading_dates(pd.DatetimeIndex([utc], tz="UTC"))[0] == day


def test_a_trading_day_opens_at_six_the_evening_before_and_the_old_one_closes_at_five():
    assert rolls.open_of(D(2025, 3, 13)) == pd.Timestamp("2025-03-12 22:00", tz="UTC")     # EDT
    assert rolls.open_of(D(2025, 12, 17)) == pd.Timestamp("2025-12-16 23:00", tz="UTC")    # EST
    assert rolls.close_before(D(2025, 3, 13)) == pd.Timestamp("2025-03-12 21:00", tz="UTC")
    assert rolls.close_before(D(2025, 3, 17)) == pd.Timestamp("2025-03-14 21:00", tz="UTC")  # Monday: Friday's close


def test_the_stitched_series_changes_contract_at_the_open_and_loses_no_bar():
    times = ["2025-03-12 20:59", "2025-03-12 22:00", "2025-03-12 22:01"]
    old = rolls.Contract("MNQH5", _bars([(t, 100.0, 1) for t in times]))
    new = rolls.Contract("MNQM5", _bars([(t, 130.0, 1) for t in times]))
    series = rolls.stitch([old, new], [rolls.Segment("MNQH5", D(2025, 3, 10)), rolls.Segment("MNQM5", D(2025, 3, 13))])
    assert list(series.index) == list(old.bars.index)
    assert list(series["close"]) == [100.0, 130.0, 130.0]


def test_hold_to_expiry_keeps_the_old_contract_through_its_last_day():
    old = rolls.Contract("MNQH5", _bars([("2025-03-20 15:00", 100.0, 9), ("2025-03-21 13:29", 100.0, 9)]))
    new = rolls.Contract("MNQM5", _bars([("2025-03-20 15:00", 130.0, 99), ("2025-03-21 14:00", 130.0, 99),
                                        ("2025-03-23 22:00", 130.0, 99)]))
    series = rolls.stitch_hold_to_expiry([old, new])
    assert [str(t) for t in series.index.strftime("%m-%d %H:%M")] == ["03-20 15:00", "03-21 13:29", "03-23 22:00"]


def test_a_contract_folder_is_read_in_delivery_order_and_a_missing_quarter_is_an_error(tmp_path):
    for symbol, day in [("MNQM5", "2025-03-03"), ("MNQZ4", "2024-12-02"), ("MNQH5", "2024-12-09")]:
        _contract(symbol, {day: 1}).bars.to_parquet(tmp_path / f"{symbol}.parquet")
    assert [c.symbol for c in rolls.load_contracts_dir(tmp_path)] == ["MNQZ4", "MNQH5", "MNQM5"]
    (tmp_path / "MNQH5.parquet").unlink()
    with pytest.raises(rolls.RollError, match="quarter is missing"):
        rolls.load_contracts_dir(tmp_path)


def test_a_one_digit_year_takes_its_decade_from_the_bars():
    assert _contract("MNQH0", {"2029-12-10": 1}).delivery == (2030, 3)


def test_the_calendar_file_round_trips(tmp_path):
    calendars = {"MNQ": [rolls.Segment("MNQH5", D(2025, 1, 2)), rolls.Segment("MNQM5", D(2025, 3, 18))]}
    path = tmp_path / "calendar.yaml"
    rolls.write_calendar(calendars, path)
    assert rolls.read_calendar(path) == calendars
    assert b"\r" not in path.read_bytes()


def test_the_schedule_names_the_next_switch_until_the_new_contract_has_opened():
    schedule = rolls.schedule_from_calendar(
        [rolls.Segment("MNQH5", D(2025, 1, 2)), rolls.Segment("MNQM5", D(2025, 3, 18))])
    switch = schedule.switches[0]
    assert (switch.from_contract, switch.to_contract) == ("MNQH5", "MNQM5")
    assert switch.close_at == pd.Timestamp("2025-03-17 21:00", tz="UTC")
    assert switch.open_at == pd.Timestamp("2025-03-17 22:00", tz="UTC")
    assert schedule.next_after(switch.close_at) == switch
    assert schedule.next_after(switch.open_at) is None


def test_version_2_needs_its_manifest(tmp_path, monkeypatch):
    monkeypatch.setenv("PROPBT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(versions, "load_default_data_version", lambda: 2)
    assert versions.default_version() == 1
    with pytest.raises(versions.DataVersionUnavailable):
        versions.data_paths(2)
    (tmp_path / "v2").mkdir()
    (tmp_path / "v2" / "manifest.json").write_text("{}")
    assert versions.default_version() == 2
    assert versions.data_paths(2)["MNQ"] == tmp_path / "v2" / "MNQ_1m.parquet"
    assert versions.data_paths(1)["MNQ"] == tmp_path / "MNQ_1m.parquet"


def test_version_1_has_no_switches_and_other_versions_do_not_exist():
    assert versions.roll_schedule("MNQ", 1) is None
    with pytest.raises(ValueError):
        versions.check_version(3)
