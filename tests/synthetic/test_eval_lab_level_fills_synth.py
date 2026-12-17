"""The level matcher on hand-built minutes: where a level is reached, what is refused, and the case that must fail
(a fill before its level was reached). No market data, no engine."""
from __future__ import annotations

import numpy as np
import pytest

from propbt.eval_lab import level_fills as lf

pytestmark = pytest.mark.synthetic
TICK = 0.25
MIN = lf.NS_PER_MINUTE
T0 = 1_700_000_000 * 10**9 // MIN * MIN          # any minute: day boundaries do not matter within a test
BAR = 5


DAY = 1440


def bars(rows: list[tuple[float, float, float, float]], days: int = 1) -> lf.MinuteBars:
    """(open, high, low, close) a minute, from T0 on; with `days` > 1 the same minutes repeat on each following day
    (a level on day k is at minute `k * DAY + m`)."""
    a = np.array(rows, dtype=float)
    ts = np.concatenate([T0 + (d * DAY + np.arange(len(a), dtype=np.int64)) * MIN for d in range(days)])
    a = np.tile(a, (days, 1))
    return lf.MinuteBars(ts, a[:, 0], a[:, 1], a[:, 2], a[:, 3])


def level(minute: int, price: float) -> lf.Level:
    """TradingView's 5-minute bar opening at `minute`."""
    return lf.Level(T0 + minute * MIN, T0 + (minute + BAR) * MIN, price)


def flat(n: int, price: float = 100.0):
    return [(price, price + 0.25, price - 0.25, price)] * n


def trade(entry, exit_, side=1, no=1):
    return {"trade_no": no, "side": side, "entry": entry, "exit": exit_}


def match(rows, trades, days=1):
    return lf.match_trades(bars(rows, days), trades, TICK)


def test_a_long_stop_entry_fills_on_the_first_minute_that_reaches_the_level_at_the_level():
    # the entry bar is minutes 5-9; price stays below 102 until minute 7
    rows = flat(5) + [(100, 100.5, 99.75, 100.25), (100.25, 101.0, 100, 100.75), (100.75, 102.5, 100.5, 102.25),
                      (102.25, 103.0, 102, 102.75), (102.75, 103.5, 102.5, 103)] + flat(10, 103)
    out = match(rows, [trade(level(5, 102.0), level(15, 103.5))])
    [row] = out["rows"]
    assert row["entry_ts_ns"] == T0 + 7 * MIN and row["decision_ts_ns"] == T0 + 6 * MIN
    assert row["entry_fill"] == 102.0 and not row["gapped"]
    assert lf.lookahead_violations(bars(rows), out["rows"], {1: (T0 + 5 * MIN, T0 + 10 * MIN)}) == []


def test_a_fill_before_the_level_was_reached_is_a_violation():
    rows = flat(5) + [(100, 100.5, 99.75, 100.25), (100.25, 101.0, 100, 100.75), (100.75, 102.5, 100.5, 102.25),
                      (102.25, 103.0, 102, 102.75), (102.75, 103.5, 102.5, 103)] + flat(10, 103)
    good = match(rows, [trade(level(5, 102.0), level(15, 103.5))])["rows"]
    early = [{**good[0], "entry_ts_ns": T0 + 6 * MIN, "decision_ts_ns": T0 + 5 * MIN}]     # a minute before
    bad = lf.lookahead_violations(bars(rows), early, {1: (T0 + 5 * MIN, T0 + 10 * MIN)})
    assert any("had not reached the entry level" in b for b in bad)
    late = [{**good[0], "entry_ts_ns": T0 + 8 * MIN, "decision_ts_ns": T0 + 7 * MIN}]      # after it was reached
    assert any("already reached" in b for b in lf.lookahead_violations(
        bars(rows), late, {1: (T0 + 5 * MIN, T0 + 10 * MIN)}))


def test_a_level_that_is_never_reached_is_unmatched_not_guessed():
    # one tick above the bar's high: inside the slack that absorbs a tick of data difference, still never reached
    rows = flat(30)
    out = match(rows, [trade(level(5, 100.5), level(15, 100.25))])
    assert out["rows"] == [] and out["unmatched"] == [{"trade_no": 1, "reason": lf.REASON_ENTRY_NEVER}]
    # a level far outside the bars is not absorbed as a price offset either (nothing corroborates one)
    far = match(rows, [trade(level(5, 105.0), level(15, 106.0))])
    assert far["rows"] == [] and far["unmatched"][0]["reason"] == lf.REASON_OFFSET


def test_an_entry_below_the_prior_close_is_a_limit_type_and_unmatched():
    rows = flat(30, 100.0)
    out = match(rows, [trade(level(5, 99.5), level(15, 100.25))])
    assert out["unmatched"][0]["reason"] == lf.REASON_LIMIT


def test_a_minute_that_opens_through_the_level_fills_at_its_open():
    rows = flat(6) + [(103.0, 103.5, 102.75, 103.25)] + flat(10, 103)
    out = match(rows, [trade(level(5, 102.0), level(15, 103.25))])
    [row] = out["rows"]
    assert row["entry_fill"] == 103.0 and row["gapped"] and out["counts"]["gapped"] == 1


def test_exits_are_a_stop_or_a_target_at_their_level_or_a_time_exit():
    up = flat(5) + [(100, 101, 100, 101)] + [(101, 101.25, 100.75, 101)] * 10
    # long entry 100.75: a later minute reaches 103 (target) and, separately, 99 (stop)
    target_rows = up + [(101, 103.5, 100.75, 103)] + flat(10, 103)
    [target] = match(target_rows, [trade(level(5, 100.75), level(15, 103.0))])["rows"]
    assert target["exit_kind"] == "target" and target["exit_fill"] == 103.0
    assert target["exit_ts_ns"] == T0 + 16 * MIN
    stop_rows = up + [(101, 101.0, 98.5, 99)] + flat(10, 99)
    [stop] = match(stop_rows, [trade(level(5, 100.75), level(15, 99.0))])["rows"]
    assert stop["exit_kind"] == "stop" and stop["exit_fill"] == 99.0
    # a short: a stop is ABOVE the entry
    down = flat(5) + [(100, 100, 99, 99)] + [(99, 99.25, 98.75, 99)] * 10 + [(99, 101.5, 98.75, 101)] + flat(10, 101)
    [short] = match(down, [trade(level(5, 99.25), level(15, 101.0), side=-1)])["rows"]
    assert short["exit_kind"] == "stop" and short["our_points"] == pytest.approx(-(101.0 - 99.25))


def test_an_exit_level_reached_before_the_exit_bar_is_a_time_exit_one_minute_before_that_bar():
    # entry 100.75 at minute 5; price has been at 101 since, so TradingView's exit at 101 on the bar opening at 15
    # (its open) was reachable all along: it cannot be a resting order
    rows = flat(5) + [(100, 101, 100, 101)] + [(101, 101.25, 100.75, 101)] * 14 + flat(10, 101)
    [row] = match(rows, [trade(level(5, 100.75), level(15, 101.0))])["rows"]
    assert row["exit_kind"] == "time" and row["exit_level"] is None
    assert row["exit_ts_ns"] == T0 + 14 * MIN and row["exit_decision_ts_ns"] == T0 + 13 * MIN
    assert row["exit_fill"] == 101.0                      # the close of that minute


def test_an_exit_that_is_never_reached_is_unmatched():
    rows = flat(5) + [(100, 101, 100, 101)] + [(101, 101.25, 100.75, 101)] * 20
    out = match(rows, [trade(level(5, 100.75), level(15, 101.5))])
    assert out["unmatched"][0]["reason"] == lf.REASON_EXIT_NEVER


SHIFTABLE = (flat(5) + [(100, 101, 100, 101)] + [(101, 101.25, 100.75, 101)] * 9 + [(101, 103.5, 101, 103)]
             + flat(10, 103))


def test_a_price_offset_is_measured_per_day_and_applied_when_a_neighbouring_day_agrees():
    days = [trade(level(5 + d * DAY, 100.75 + 81.0), level(15 + d * DAY, 103.0 + 81.0), no=d + 1) for d in (0, 1)]
    out = match(SHIFTABLE, days, days=2)
    assert [r["trade_no"] for r in out["rows"]] == [1, 2]
    for row in out["rows"]:
        assert row["entry_offset"] == pytest.approx(81.0, abs=2.0)          # roll-sized, found from the levels alone
        assert abs(row["entry_level"] - 100.75) <= 2.0
    assert all(d.value is not None and d.levels == 2 for d in out["offsets"].values())
    same = match(SHIFTABLE, [trade(level(5, 100.75), level(15, 103.0))])
    assert next(iter(same["offsets"].values())).value == 0.0          # offset 0 is measured to be consistent


def test_an_offset_on_one_day_alone_is_not_believed():
    out = match(SHIFTABLE, [trade(level(5, 100.75 + 81.0), level(15, 103.0 + 81.0))])
    assert out["rows"] == [] and out["unmatched"][0]["reason"] == lf.REASON_OFFSET


def test_levels_that_no_single_offset_explains_leave_the_trade_unmatched():
    out = match(SHIFTABLE, [trade(level(5, 100.75), level(15, 103.0 + 60.0))])
    assert out["unmatched"][0]["reason"] == lf.REASON_OFFSET


def test_a_trade_must_enter_after_the_previous_trade_leaves():
    rows = flat(5) + [(100, 101, 100, 101)] + [(101, 101.25, 100.75, 101)] * 3 + [(101, 103.5, 101, 103)] + flat(20, 103)
    # the first trade's target is reached on minute 9; the second claims an entry whose level is reached on that minute
    out = match(rows, [trade(level(5, 100.75), level(5, 103.0), no=1), trade(level(5, 103.25), level(15, 103.0), no=2)])
    assert [r["trade_no"] for r in out["rows"]] == [1]
    assert out["unmatched"] == [{"trade_no": 2, "reason": lf.REASON_OVERLAP}]
