"""propbt/data/synthetic.py: the generator's own contract (schema, calendar, structure, determinism).

None of this needs licensed data; it runs in CI like every other unmarked test.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from propbt.config import DATA_DIR_ENV
from propbt.data import synthetic as syn
from propbt.data.loader import compute_integrity_report, load_ohlcv, validate_schema
from propbt.data.news import load_news_events

FINGERPRINT = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_golden" / "data_fingerprint.json"
TICK = {"MNQ": 0.25, "MES": 0.25, "ZN": 1 / 64}


@pytest.fixture(scope="module")
def market() -> dict[str, pd.DataFrame]:
    return syn.generate()


def _et(df: pd.DataFrame) -> pd.DatetimeIndex:
    return df.index.tz_convert("America/New_York")


# ---- determinism ----------------------------------------------------------------------------------------------

def test_the_same_seed_gives_bit_identical_frames(market):
    again = syn.generate()
    for symbol, df in market.items():
        assert syn.frame_digest(df) == syn.frame_digest(again[symbol])
        pd.testing.assert_frame_equal(df, again[symbol], check_exact=True)


def test_a_different_seed_gives_a_different_market(market):
    other = syn.generate(syn.default_spec(seed=syn.DEFAULT_SEED + 1))
    for symbol in market:
        assert syn.frame_digest(market[symbol]) != syn.frame_digest(other[symbol])


def test_the_files_are_byte_identical_too(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    syn.write_data_dir(a)
    syn.write_data_dir(b)
    for name in ("MNQ_1m.parquet", "MES_1m.parquet", "ZN_1m.parquet", "news_events.csv"):
        assert (a / name).read_bytes() == (b / name).read_bytes(), name


def test_the_directory_is_marked_synthetic_and_the_marker_is_reproducible(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    syn.write_data_dir(a)
    syn.write_data_dir(b)
    assert syn.is_synthetic_dir(a) and syn.is_synthetic_dir(b)
    assert (a / syn.SYNTHETIC_MARKER).read_bytes() == (b / syn.SYNTHETIC_MARKER).read_bytes()
    marker = json.loads((a / syn.SYNTHETIC_MARKER).read_text(encoding="utf-8"))
    assert marker == {"generator_version": syn.GENERATOR_VERSION, "seed": syn.DEFAULT_SEED, "symbols": ["MNQ", "MES", "ZN"]}
    assert str(tmp_path) not in json.dumps(marker)


def test_a_directory_without_the_marker_is_not_synthetic(tmp_path):
    assert not syn.is_synthetic_dir(tmp_path)
    assert not syn.is_synthetic_dir(tmp_path / "missing")


def test_the_frozen_fingerprint_still_matches():
    """A change to the generator (or to numpy/pandas arithmetic it relies on) changes every synthetic result,
    so say so here, with its own cause, before any golden fails. Re-record deliberately:
    python -m tests.fixtures.record_synthetic_golden"""
    frozen = json.loads(FINGERPRINT.read_text(encoding="utf-8"))
    assert frozen["generator_version"] == syn.GENERATOR_VERSION
    assert frozen["seed"] == syn.DEFAULT_SEED
    assert frozen["digests"] == syn.spec_fingerprint(), "the generator's output changed; re-record the synthetic goldens"


# ---- schema ---------------------------------------------------------------------------------------------------

def test_the_frames_are_in_the_loaders_schema_and_clean(market):
    assert set(market) == {"MNQ", "MES", "ZN"}
    for symbol, df in market.items():
        validate_schema(df, symbol=symbol)
        report = compute_integrity_report(df, symbol)
        assert report.is_clean(), (symbol, report)
        assert report.n_zero_volume == 0
        assert df.index.is_unique and df.index.is_monotonic_increasing


def test_every_price_is_on_the_tick_grid(market):
    for symbol, df in market.items():
        ticks = df[["open", "high", "low", "close"]].to_numpy() / TICK[symbol]
        assert np.array_equal(ticks, np.round(ticks)), symbol


def test_the_files_round_trip_through_the_real_loader(tmp_path, monkeypatch, market):
    monkeypatch.setenv(DATA_DIR_ENV, str(tmp_path))
    assert syn.main(["--out", str(tmp_path)]) == 0
    for symbol, df in market.items():
        loaded = load_ohlcv(symbol)
        assert syn.frame_digest(loaded) == syn.frame_digest(df)
    news = load_news_events(tmp_path / "news_events.csv")
    assert len(news) > 0 and set(news["impact"]) == {"high", "medium"}


# ---- calendar -------------------------------------------------------------------------------------------------

def test_there_is_never_a_bar_in_the_daily_halt_or_over_a_weekend(market):
    for symbol, df in market.items():
        ny = _et(df)
        minute = ny.hour * 60 + ny.minute
        assert not ((minute >= 17 * 60) & (minute < 18 * 60)).any(), symbol
        wd = ny.weekday
        fri_after = (wd == 4) & (minute >= 17 * 60)
        sat = wd == 5
        sun_before = (wd == 6) & (minute < 18 * 60)
        assert not (fri_after | sat | sun_before).any(), symbol


def test_every_trading_day_reopens_at_1800_et(market):
    ny = _et(market["MNQ"])
    for block in syn.DEFAULT_BLOCKS:
        for day in syn.trading_days(block):
            evening = pd.Timestamp(day - dt.timedelta(days=1)).replace(hour=18).tz_localize("America/New_York")
            assert evening.tz_convert("UTC") in market["MNQ"].index, (day, ny[0])


def test_the_dst_change_moves_the_utc_reopen_and_nothing_else(market):
    idx = market["MNQ"].index
    before = pd.Timestamp("2023-03-05 23:00", tz="UTC")      # Sunday evening, EST
    after = pd.Timestamp("2023-03-12 22:00", tz="UTC")       # Sunday evening, EDT: the same 18:00 ET an hour earlier in UTC
    assert before in idx and after in idx
    assert pd.Timestamp("2023-03-12 23:00", tz="UTC") in idx   # and the UTC hour that used to be the reopen is just a bar now
    assert pd.Timestamp("2025-03-09 22:00", tz="UTC") in idx   # 2025's spring change
    # the NY open is a constant wall-clock 09:30 ET, so 14:30Z in EST and 13:30Z in EDT
    assert pd.Timestamp("2023-03-07 14:30", tz="UTC") in idx and pd.Timestamp("2023-03-14 13:30", tz="UTC") in idx


def test_a_fall_back_window_has_the_other_dst_change():
    spec = syn.SyntheticSpec(blocks=(syn.Block(dt.date(2023, 10, 30), dt.date(2023, 11, 10),
                                               (("MNQ", 14000.0), ("MES", 4400.0), ("ZN", 106.0))),))
    market = syn.generate(spec)
    idx = market["MNQ"].index
    assert pd.Timestamp("2023-11-05 23:00", tz="UTC") in idx        # Sunday 18:00 EST
    assert pd.Timestamp("2023-10-29 22:00", tz="UTC") in idx        # the Sunday before: 18:00 EDT, an hour earlier in UTC
    assert pd.Timestamp("2023-11-05 22:00", tz="UTC") not in idx    # 17:00 EST that Sunday: the market is still shut
    assert pd.Timestamp("2023-11-06 14:30", tz="UTC") in idx        # NY open, EST
    assert pd.Timestamp("2023-11-03 13:30", tz="UTC") in idx        # NY open, EDT
    assert compute_integrity_report(market["MNQ"], "MNQ").is_clean()


def test_the_closed_day_and_the_outages_are_gaps(market):
    df = market["MNQ"]
    held = df.loc["2024-02-18 23:00":"2024-02-19 22:00"]             # Presidents' Day: no session at all
    assert len(held) == 0
    for block in syn.DEFAULT_BLOCKS:
        for start, end in block.outages:
            s, e = pd.Timestamp(start, tz="America/New_York"), pd.Timestamp(end, tz="America/New_York")
            assert len(df.loc[s.tz_convert("UTC"):e.tz_convert("UTC") - pd.Timedelta(minutes=1)]) == 0
            assert len(df.loc[s.tz_convert("UTC") - pd.Timedelta(minutes=5):s.tz_convert("UTC") - pd.Timedelta(minutes=1)]) > 0


def test_the_gap_report_sees_halts_weekends_and_the_outage(market):
    gaps = compute_integrity_report(market["MNQ"], "MNQ").gaps
    assert gaps.maintenance_halt > 40 and gaps.weekend_holiday >= 10


# ---- structure ------------------------------------------------------------------------------------------------

def test_volatility_and_volume_vary_by_session(market):
    df = market["MNQ"]
    ny = _et(df)
    rng = (df["high"] - df["low"]).to_numpy()
    hour = ny.hour.to_numpy()
    rth = (hour >= 10) & (hour < 16)
    night = (hour >= 0) & (hour < 2)
    assert rng[rth].mean() > 3.0 * rng[night].mean()
    vol = df["volume"].to_numpy().astype(float)
    assert vol[rth].mean() > 8.0 * vol[night].mean()
    march_2023 = (df["high"] - df["low"]).loc[:"2023-04-01"]
    assert 3.0 < march_2023.mean() < 9.0     # the real MNQ's 1-minute range that month: ~5-6 points


def test_bars_open_away_from_the_previous_close_some_of_the_time(market):
    df = market["MNQ"]
    same = (df["open"].to_numpy()[1:] == df["close"].to_numpy()[:-1]).mean()
    assert 0.1 < same < 0.5            # real data: ~22%


def test_the_market_has_weekend_gaps_and_a_trend_day(market):
    df = market["MNQ"]
    block = df.loc["2023-02-26":"2023-03-25"]
    daily = block["close"].groupby(_et(block).date).agg(["first", "last"])
    day_move = ((daily["last"] - daily["first"]) / daily["first"]).abs()
    assert day_move.max() > 0.012
    mondays = block.index[(block.index.tz_convert("America/New_York").weekday == 6)]
    assert len(mondays) > 0


def test_mes_follows_mnq_and_zn_is_sparse(market):
    both = pd.concat({"mnq": market["MNQ"]["close"], "mes": market["MES"]["close"]}, axis=1).dropna()
    r = both.diff().dropna()
    assert r["mnq"].corr(r["mes"]) > 0.6
    assert len(market["ZN"]) < 0.4 * len(market["MNQ"])
    assert market["MES"]["close"].max() < 8000 and market["MNQ"]["close"].min() > 9000


def test_the_news_calendar_is_sorted_utc_and_has_a_shock_in_the_bars(market):
    news = syn.news_events()
    stamps = pd.to_datetime(news["timestamp_utc"], utc=True)
    assert stamps.is_monotonic_increasing and len(news) >= 12
    df = market["MNQ"]
    high = stamps[news["impact"] == "high"]
    ranges = (df["high"] - df["low"])
    at = ranges.reindex(high).dropna()
    assert len(at) == len(high)
    assert at.median() > 2.0 * ranges.median()
