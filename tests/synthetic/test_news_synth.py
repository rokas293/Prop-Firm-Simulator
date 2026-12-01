"""The synthetic news calendar, and the ports of the two `needs_data` news checks that are about the data.

`test_news.py::test_real_news_events_csv_loads_cleanly` asserts what is true of the licensed file only (every row
high impact, first event in 2021). Ported: the same loader contract (non-empty, sorted UTC index, the three
columns) on the synthetic file, with its own facts. `test_news_spike.py::test_build_news_legs_scopes_events_to_date_range`
passes as written on any market but is vacuous without events in 2022; the port scopes to a year the synthetic
calendar has, and asserts the legs really hold events there and none outside it.
"""
from __future__ import annotations

import pandas as pd
import pytest

from propbt.config import PROJECT_ROOT, data_dir
from propbt.data.news import load_news_events
from propbt.strategy.news_spike import build_news_legs, load_news_spike_config

pytestmark = pytest.mark.synthetic


def test_the_synthetic_news_file_loads_cleanly(synthetic_env):
    df = load_news_events(data_dir() / "news_events.csv")
    assert len(df) > 0
    assert set(df["impact"]) == {"high", "medium"}
    assert df.index.is_monotonic_increasing and str(df.index.tz) == "UTC"
    assert sorted(set(df.index.year)) == [2023, 2024, 2025]


def test_build_news_legs_scopes_events_to_date_range(synthetic_env):
    cfg = load_news_spike_config(PROJECT_ROOT / "propbt" / "config" / "strategy.yaml")
    assert cfg.events_path == data_dir() / "news_events.csv"
    legs = build_news_legs(cfg, start="2023-01-01", end="2023-12-31")
    assert len(legs) == 2  # continuation + mean_reversion both enabled
    for leg in legs:
        stamps = leg._event_timestamps
        assert len(stamps) > 0                                     # not vacuous: the calendar has 2023 events
        assert all(ts.year == 2023 for ts in stamps)
        assert all(pd.Timestamp(ts).tz is not None for ts in stamps)
    # only HIGH impact events count by default; the medium ones in the file are filtered out
    all_events = load_news_events(cfg.events_path)
    n_high_2023 = int(((all_events["impact"] == "high") & (all_events.index.year == 2023)).sum())
    assert len(legs[0]._event_timestamps) == n_high_2023
