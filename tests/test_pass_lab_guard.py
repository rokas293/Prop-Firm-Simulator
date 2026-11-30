"""E2's data guard: no bar at or after the in-sample cut ever reaches Pass Lab."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest

from propbt.config import PROJECT_ROOT, data_dir, load_sessions
from propbt.research.pass_lab import guard
from propbt.research.pass_lab.guard import (
    OutOfSampleRefused, assert_in_sample, attempt_start_dates, attempt_window_end, engine_phantom_days, in_sample_cut,
    load_in_sample, trading_days,
)
from tests.conftest import make_ohlcv

PACKAGE_DIR = Path(guard.__file__).parent


def _bars(start: str, periods: int):
    idx = pd.date_range(start, periods=periods, freq="1min", tz="UTC")
    n = len(idx)
    return make_ohlcv(idx, [100.0] * n, [100.5] * n, [99.5] * n, [100.0] * n, [10] * n)


def test_the_cut_is_the_open_of_oos_first_trading_day_not_a_calendar_date():
    assert in_sample_cut() == pd.Timestamp("2024-10-13 22:00:00", tz="UTC")
    # Those Sunday-evening bars are on the last in-sample calendar date but belong to the OOS trading day.
    assert trading_days(_bars("2024-10-13 22:00:00", 1), load_sessions()) == [dt.date(2024, 10, 14)]


def test_load_in_sample_drops_every_row_at_or_after_the_cut(tmp_path):
    path = tmp_path / "X_1m.parquet"
    _bars("2024-10-13 21:58:00", 5).to_parquet(path)   # 21:58, 21:59, 22:00, 22:01, 22:02
    df = load_in_sample("X", {"X": path})
    assert list(df.index) == [pd.Timestamp("2024-10-13 21:58:00", tz="UTC"), pd.Timestamp("2024-10-13 21:59:00", tz="UTC")]
    assert df.index.name == "ts_event"


def test_assert_in_sample_refuses_a_frame_reaching_the_cut():
    assert_in_sample(_bars("2024-10-13 21:58:00", 2))
    with pytest.raises(OutOfSampleRefused):
        assert_in_sample(_bars("2024-10-13 21:58:00", 3))


def test_start_dates_drop_the_partial_first_day_and_the_last_59():
    days = [dt.date(2022, 1, 1) + dt.timedelta(days=i) for i in range(839)]
    starts = attempt_start_dates(days)
    assert len(starts) == 779
    assert starts[0] == days[1]
    assert starts[-1] == days[839 - 60]


def test_window_end_is_the_next_trading_day_open_and_never_past_the_cut():
    sessions = load_sessions()
    days = [dt.date(2024, 7, 1) + dt.timedelta(days=i) for i in range(70)] + [dt.date(2024, 10, 11)]
    assert attempt_window_end(days, days[0], sessions) == pd.Timestamp("2024-08-29 22:00:00", tz="UTC")  # EDT
    assert attempt_window_end(days, days[len(days) - 60], sessions) == in_sample_cut(sessions)
    with pytest.raises(OutOfSampleRefused):
        attempt_window_end(days, days[len(days) - 59], sessions)


def test_the_calendar_uses_wall_clock_days_and_the_engine_phantom_day_is_reported():
    # 2023-11-05 is a fall-back Sunday: 18:00 ET there is 23:00 UTC. Known engine issue, E2_prereg section 10.
    sessions = load_sessions()
    df = _bars("2023-11-05 23:00:00", 400)
    assert trading_days(df, sessions) == [dt.date(2023, 11, 6)]
    assert engine_phantom_days(df, sessions) == [dt.date(2023, 11, 5)]


def test_no_phantom_day_on_an_ordinary_sunday_or_the_spring_change():
    sessions = load_sessions()
    assert engine_phantom_days(_bars("2023-10-29 22:00:00", 400), sessions) == []
    assert engine_phantom_days(_bars("2023-03-12 22:00:00", 400), sessions) == []


def test_only_the_guard_reads_bar_files():
    forbidden = ("load_ohlcv", "read_parquet", "ParquetFile", "load_data_paths", "read_csv", "np.load", "pyarrow",
                 "duckdb", "polars")
    runners = PROJECT_ROOT / "reports" / "E2"
    candidates = [*PACKAGE_DIR.rglob("*.py"), *(runners.rglob("*.py") if runners.exists() else [])]
    assert any(path.name == "policy.py" for path in candidates)
    for path in candidates:
        # freeze.py hashes raw bytes and names library versions; cache.py reads only its own in-sample arrays
        if path.name in ("guard.py", "freeze.py", "cache.py"):
            continue
        text = path.read_text(encoding="utf-8")
        assert not any(word in text for word in forbidden), path.name


@pytest.mark.needs_data
@pytest.mark.parametrize("symbol", ["MNQ", "MES"])
@pytest.mark.skipif(not (data_dir() / "MNQ_1m.parquet").exists(), reason="market data is not in the repo")
def test_real_files_give_the_pre_registered_calendar(symbol):
    df = load_in_sample(symbol)
    assert df.index[-1] < in_sample_cut()
    days = trading_days(df, load_sessions())
    assert len(days) == 839
    assert days[0] == dt.date(2021, 7, 16) and days[-1] == dt.date(2024, 10, 11)
    assert len(attempt_start_dates(days)) == 779
    assert engine_phantom_days(df, load_sessions()) == [dt.date(2021, 11, 7), dt.date(2022, 11, 6), dt.date(2023, 11, 5)]
    # every start date resolves to a real session open
    assert all(attempt_window_end(days, d, load_sessions()) <= in_sample_cut() for d in attempt_start_dates(days)[::50])
