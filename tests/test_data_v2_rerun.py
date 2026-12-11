"""The data version re-run's comparison (propbt/research/data_v2_rerun.py). No market data needed."""
from __future__ import annotations

from propbt.research.data_v2_rerun import differing_trades


def _trade(entry: str) -> list:
    return [entry, "long", 100.0, entry, 101.0, 2.0, "take_profit"]


def test_the_sunday_evening_that_opens_an_expiry_week_belongs_to_it():
    sunday_evening = _trade("2021-09-13T00:03:00+00:00")   # Sunday 12 Sep, 20:03 ET: Monday's trading day
    friday_evening_before = _trade("2021-09-10T15:00:00+00:00")
    assert differing_trades([sunday_evening], []) == (1, 0, 0, 0)
    assert differing_trades([], [sunday_evening]) == (0, 1, 0, 0)
    assert differing_trades([friday_evening_before], []) == (0, 0, 1, 0)


def test_the_week_after_expiry_is_outside_it_and_equal_trades_do_not_count():
    next_week = _trade("2021-09-19T23:00:00+00:00")        # Sunday 19 Sep, 19:00 ET: Monday 20 Sep, not expiry week
    assert differing_trades([next_week], [next_week]) == (0, 0, 0, 0)
    assert differing_trades([next_week], []) == (0, 0, 1, 0)
