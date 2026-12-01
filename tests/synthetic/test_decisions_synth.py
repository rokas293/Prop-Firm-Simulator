"""Decision records on the synthetic market: the ports of tests/test_decisions.py's pinned-window checks.

The originals pin UTC windows around real trades (2022-10-12 does not exist in the synthetic calendar). The
causality harness (`_run`, `_assert_records_same_through`, `HistoryLeak`) and every assertion are the
originals'; only where the windows are changes: DISCOVERED, as +-6 bars around the first NY-open continuation
decision and the first mean-reversion entry of the day's full run. 2023-03-14 is the EDT day (after the
2023-03-12 spring change) standing in for 2022-10-12; 2023-03-07 is EST.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from tests.test_decisions import _assert_records_same_through, _day_frame, _run

pytestmark = pytest.mark.synthetic

DAYS = [("2023-03-07", "2023-03-07 22:00"), ("2023-03-14", "2023-03-14 21:00")]
WIDTH = 6


def discover(full, df: pd.DataFrame) -> list[pd.Timestamp]:
    entries = [r for r in full.records if r["kind"] == "entry"]
    ny = next(r for r in entries if r["leg"] == "continuation" and r["session"] == "ny")
    mr = next(r for r in entries if r["leg"] == "mean_reversion")
    out: set[pd.Timestamp] = set()
    for rec in (ny, mr):
        p = df.index.get_loc(pd.Timestamp(rec["time"], unit="s", tz="UTC"))
        out.update(df.index[max(0, p - WIDTH): p + WIDTH + 1])
    return sorted(out)


@pytest.mark.parametrize("day,end", DAYS, ids=[d[0] for d in DAYS])
def test_every_record_given_truncated_data_equals_the_one_given_the_full_dataset(mnq, day, end):
    df, start = _day_frame(mnq, day, end)
    _, full = _run(df, start, record=True)
    ts_list = discover(full, df)
    assert len(ts_list) >= 20
    in_windows = [r for r in full.records if pd.Timestamp(r["time"], unit="s", tz="UTC") in set(ts_list)]
    assert "entry" in {r["kind"] for r in in_windows}
    for t in ts_list:
        _, cut = _run(df.loc[:t], start, record=True)
        _assert_records_same_through(t, full, cut, "truncation")


@pytest.mark.parametrize("day,end", DAYS, ids=[d[0] for d in DAYS])
def test_scrambling_every_bar_after_t_changes_no_record_at_or_before_t(mnq, day, end):
    df, start = _day_frame(mnq, day, end)
    _, full = _run(df, start, record=True)
    rng = np.random.default_rng(20261014)
    decided = [pd.Timestamp(r["time"], unit="s", tz="UTC") for r in full.records if r["kind"] in ("entry", "skip")]
    assert decided
    cuts = []
    for ts in decided[:4]:
        p = df.index.get_loc(ts)
        cuts += [df.index[p - 1], ts]
    cuts += [df.index[i] for i in rng.integers(100, len(df) - 5, size=3)]
    for t in cuts:
        p = df.index.get_loc(t)
        garbage = df.copy()
        n = len(garbage) - p - 1
        for col in ("open", "high", "low", "close"):
            garbage.iloc[p + 1:, garbage.columns.get_loc(col)] = df[col].iloc[p + 1:].to_numpy() * (1 + rng.uniform(-0.04, 0.04, n))
        garbage.iloc[p + 1:, garbage.columns.get_loc("volume")] = rng.integers(1, 5000, n).astype("uint64")
        _, scrambled = _run(garbage, start, record=True)
        _assert_records_same_through(t, full, scrambled, f"scramble after {t}")


def test_the_record_check_detects_a_leak(mnq):
    """A strategy handed the whole frame writes records that depend on the future; the same comparison must fail."""
    df, start = _day_frame(mnq, "2023-03-07", "2023-03-07 22:00")
    _, honest = _run(df, start, record=True)
    ts_list = discover(honest, df)
    _, full = _run(df, start, record=True, leaky=True)
    with pytest.raises(AssertionError):
        for t in ts_list:
            _, cut = _run(df.loc[:t], start, record=True, leaky=True)
            _assert_records_same_through(t, full, cut, "leaky truncation")

