"""No-overnight / no-weekend / no-news in the engine (propbt/engine/restrictions.py,
FXR_V2_SPEC.md section 8 G10c). The rule is the browser sim broker's, so these pin the
same arithmetic; the engine stays unchanged when a rule set leaves them off."""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
from pathlib import Path

import pandas as pd
import pytest

from propbt.config import PropRulesConfig, load_contracts, load_prop_rules, load_sessions
from propbt.engine import restrictions as R
from propbt.engine.backtester import run_backtest
from propbt.engine.events import FillType, Order, OrderType, Side
from propbt.engine.stepper import EngineStepper
from tests.conftest import make_ohlcv

VECTORS = Path(__file__).parent / "fixtures" / "restrictions_vectors.json"


def utc(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz="UTC")


def et(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz="America/New_York").tz_convert("UTC")


def cfg(**kw) -> PropRulesConfig:
    return dataclasses.replace(load_prop_rules(), **kw)


# ---- the arithmetic ---------------------------------------------------------------------

def test_the_close_is_in_et_wall_clock_so_it_moves_with_dst():
    rule = R.holding_rule(True, False, "16:10")
    assert R.next_close_after(rule, et("2025-01-06 10:00")) == utc("2025-01-06 21:10")   # EST, UTC-5
    assert R.next_close_after(rule, et("2025-07-07 10:00")) == utc("2025-07-07 20:10")   # EDT, UTC-4


def test_no_overnight_closes_every_weekday_and_skips_the_weekend():
    rule = R.holding_rule(True, False, "16:10")
    fri = et("2025-01-10 16:10")
    assert R.next_close_after(rule, fri - pd.Timedelta(minutes=1)) == fri
    assert R.next_close_after(rule, fri) == et("2025-01-13 16:10")      # strictly after: Monday's


def test_no_weekend_only_closes_on_fridays():
    rule = R.holding_rule(False, True, "16:10")
    assert R.next_close_after(rule, et("2025-01-06 10:00")) == et("2025-01-10 16:10")
    assert R.next_close_after(rule, et("2025-01-10 16:10")) == et("2025-01-17 16:10")


def test_neither_restriction_or_no_close_time_means_nothing_to_enforce():
    assert R.holding_rule(False, False, "16:10") is None
    assert R.holding_rule(True, False, None) is None
    assert R.holding_rule(True, False, "25:99") is None


def test_entries_are_refused_from_the_close_until_the_18h_reopen():
    rule = R.holding_rule(True, False, "16:10")
    assert not R.holding_refusal(rule, et("2025-01-06 16:09"))
    assert R.holding_refusal(rule, et("2025-01-06 16:10"))
    assert R.holding_refusal(rule, et("2025-01-06 16:59"))
    assert not R.holding_refusal(rule, et("2025-01-06 18:00"))
    assert not R.holding_refusal(rule, et("2025-01-07 09:30"))


def test_news_window_edges_are_inside_and_a_bar_is_judged_by_its_open_or_its_close():
    events = [et("2025-01-06 08:30")]
    rule = R.Restrictions(news=R.news_rule(True, 5, events))
    assert rule.entry_refusal(et("2025-01-06 08:25")) == R.REASON_NEWS_WINDOW     # edge, inclusive
    assert rule.entry_refusal(et("2025-01-06 08:35")) == R.REASON_NEWS_WINDOW
    assert rule.entry_refusal(et("2025-01-06 08:24")) == R.REASON_NEWS_WINDOW     # its close (08:25) is in
    assert rule.entry_refusal(et("2025-01-06 08:23")) is None
    assert rule.entry_refusal(et("2025-01-06 08:36")) is None


def test_news_rule_without_a_calendar_cannot_be_enforced():
    assert R.news_rule(True, 5, None) is None
    assert R.news_rule(False, 5, [et("2025-01-06 08:30")]) is None


def test_shared_vectors_with_the_browser_implementation():
    """tests/fixtures/restrictions_vectors.json is read by holdingRestrictions.test.ts too."""
    data = json.loads(VECTORS.read_text(encoding="utf-8"))
    for v in data["holding"]:
        rule = R.holding_rule(v["no_overnight"], v["no_weekend"], v["close_time"])
        nxt = R.next_close_after(rule, pd.Timestamp(v["after"], unit="s", tz="UTC"))
        assert int(nxt.value // 1_000_000_000) == v["next_close"], v
    for v in data["refusal"]:
        rule = R.holding_rule(v["no_overnight"], v["no_weekend"], v["close_time"])
        assert R.holding_refusal(rule, pd.Timestamp(v["at"], unit="s", tz="UTC")) is v["refused"], v


# ---- the engine -------------------------------------------------------------------------

class Once:
    """Decides a market long on one bar (the bar whose ts is `at`) and, optionally, again later."""

    def __init__(self, *at: pd.Timestamp, sl=500.0, tp=500.0, contracts=1):
        self.at, self.sl, self.tp, self.contracts = set(at), sl, tp, contracts

    def on_bar(self, state):
        if state.bar.ts not in self.at:
            return []
        return [Order(ts=state.bar.ts, symbol=state.symbol, side=Side.LONG, order_type=OrderType.MARKET,
                      contracts=self.contracts, sl_points=self.sl, tp_points=self.tp)]


def bars(start: str, n: int, *, step: float = 0.0, base: float = 20000.0, minutes=None) -> pd.DataFrame:
    idx = pd.DatetimeIndex(minutes) if minutes is not None else pd.date_range(et(start), periods=n, freq="1min")
    opens = [base + step * i for i in range(len(idx))]
    return make_ohlcv(idx, opens, [o + 1 for o in opens], [o - 1 for o in opens], [o + 0.5 for o in opens], [10] * len(idx))


def run(df, strategy, config, *, news=None, slippage=1):
    return run_backtest(
        df, symbol="MNQ", strategy=strategy, contracts=load_contracts(), prop_rules_config=config,
        sessions_config=load_sessions(), slippage_ticks=slippage, news_events=news,
    )


OVERNIGHT = dict(no_overnight=True, close_time="16:10")


def test_a_position_is_flattened_at_the_close_of_the_bar_that_reaches_it():
    df = bars("2025-01-06 15:50", 40)                      # 15:50 .. 16:29 ET
    r = run(df, Once(et("2025-01-06 15:52")), cfg(**OVERNIGHT))
    kinds = [(f.fill_type, f.ts) for f in r.fills]
    assert kinds[0] == (FillType.ENTRY, et("2025-01-06 15:53"))
    flat = [f for f in r.fills if f.fill_type is FillType.SESSION_CLOSE_FLATTEN]
    assert len(flat) == 1
    # the 16:09 bar ends at 16:10: flat at ITS close (+ the engine's adverse slippage on a market exit)
    assert flat[0].ts == et("2025-01-06 16:09")
    last_close = float(df.loc[et("2025-01-06 16:09"), "close"])
    assert flat[0].price == last_close - 1 * load_contracts()["MNQ"].tick_size


def test_nothing_fills_between_the_close_and_the_reopen():
    df = bars("2025-01-06 15:50", 50)
    r = run(df, Once(et("2025-01-06 16:09"), et("2025-01-06 16:20")), cfg(**OVERNIGHT))
    assert [f for f in r.fills if f.fill_type is FillType.ENTRY] == []
    assert [x.reason for x in r.rejections] == [R.REASON_AFTER_CLOSE, R.REASON_AFTER_CLOSE]


def test_a_close_that_falls_in_a_data_gap_is_applied_at_the_last_bar_before_it():
    before = pd.date_range(et("2025-01-06 15:50"), periods=16, freq="1min")          # .. 16:05
    after = pd.date_range(et("2025-01-06 16:30"), periods=5, freq="1min")
    df = bars("", 0, minutes=list(before) + list(after))
    s = EngineStepper(symbol="MNQ", contracts=load_contracts(), prop_rules_config=cfg(**OVERNIGHT),
                      sessions_config=load_sessions(), slippage_ticks=0, strategy=Once(et("2025-01-06 15:52")))
    s.append(df)
    outs = []
    while (o := s.step()) is not None:
        outs.append(o)
    flat = [f for f in s.portfolio.fills if f.fill_type is FillType.SESSION_CLOSE_FLATTEN]
    assert len(flat) == 1 and flat[0].ts == et("2025-01-06 16:05")
    assert flat[0].price == float(df.loc[et("2025-01-06 16:05"), "close"])
    # it was discovered when the first bar after the gap arrived, and nothing filled on that bar
    assert any(f.fill_type is FillType.SESSION_CLOSE_FLATTEN for f in outs[16].fills)
    assert outs[16].bar.ts == et("2025-01-06 16:30")


def test_a_pending_order_is_cancelled_at_the_close():
    df = bars("2025-01-06 16:00", 20)
    s = EngineStepper(symbol="MNQ", contracts=load_contracts(), prop_rules_config=cfg(**OVERNIGHT),
                      sessions_config=load_sessions(), slippage_ticks=0, strategy=Once(et("2025-01-06 16:09")))
    s.append(df)
    s.run()
    assert s.broker.pending_orders == []
    assert [f for f in s.portfolio.fills if f.fill_type is FillType.ENTRY] == []


def test_no_weekend_leaves_a_thursday_position_alone_and_flattens_on_friday():
    thu = bars("2025-01-09 15:50", 40)
    r = run(thu, Once(et("2025-01-09 15:52")), cfg(no_overnight=False, no_weekend=True, close_time="16:10"))
    assert [f.fill_type for f in r.fills] == [FillType.ENTRY]
    fri = bars("2025-01-10 15:50", 40)
    r = run(fri, Once(et("2025-01-10 15:52")), cfg(no_overnight=False, no_weekend=True, close_time="16:10"))
    assert [f.fill_type for f in r.fills][-1] is FillType.SESSION_CLOSE_FLATTEN


def test_a_news_window_refuses_entries_but_never_exits():
    # an entry decided on the 08:22 bar would fill at 08:23 (its close 08:24: outside); 08:24's fills at 08:25 (in)
    df = bars("2025-01-06 08:15", 40)
    news = [et("2025-01-06 08:30")]
    r = run(df, Once(et("2025-01-06 08:22"), et("2025-01-06 08:23"), et("2025-01-06 08:40")),
            cfg(no_news=True, news_window_minutes=5), news=news)
    entries = [f.ts for f in r.fills if f.fill_type is FillType.ENTRY]
    assert entries == [et("2025-01-06 08:23")]                      # decided 08:22, filled 08:23
    refused = [(x.ts, x.reason) for x in r.rejections]
    assert (et("2025-01-06 08:24"), R.REASON_NEWS_WINDOW) in refused   # 08:24's close (08:25) is inside


def test_an_open_position_is_stopped_out_inside_a_news_window():
    df = bars("2025-01-06 08:15", 30)
    df.loc[et("2025-01-06 08:30"), "low"] = 19000.0                    # the event bar takes out the stop
    r = run(df, Once(et("2025-01-06 08:16"), sl=20.0, tp=500.0), cfg(no_news=True), news=[et("2025-01-06 08:30")])
    kinds = [f.fill_type for f in r.fills]
    assert kinds == [FillType.ENTRY, FillType.STOP_LOSS]
    assert r.fills[1].ts == et("2025-01-06 08:30")


# ---- off by default / streaming -------------------------------------------------------------

def test_with_every_restriction_off_the_run_is_unchanged_and_news_events_are_ignored():
    df = bars("2025-01-06 08:15", 120, step=0.25)
    plain = run(df, Once(et("2025-01-06 08:16"), et("2025-01-06 08:40"), sl=8.0, tp=8.0), load_prop_rules())
    with_news = run(df, Once(et("2025-01-06 08:16"), et("2025-01-06 08:40"), sl=8.0, tp=8.0), load_prop_rules(),
                    news=[et("2025-01-06 08:30")])
    assert plain.fills == with_news.fills and plain.rejections == with_news.rejections
    assert plain.equity_log == with_news.equity_log


@pytest.mark.parametrize("sizes", [[1], [7], [60], [1, 59, 3, 600, 17], [10_000]])
def test_streaming_with_restrictions_equals_the_offline_run(sizes):
    df = bars("2025-01-06 14:00", 400, step=0.1)                       # 14:00 .. 20:39 ET: crosses the close and the reopen
    config = cfg(no_overnight=True, close_time="16:10", no_news=True, news_window_minutes=5)
    news = [et("2025-01-06 14:45"), et("2025-01-06 19:00")]
    strat = lambda: Once(et("2025-01-06 14:10"), et("2025-01-06 14:42"), et("2025-01-06 15:55"), et("2025-01-06 16:20"),
                         et("2025-01-06 18:30"), sl=30.0, tp=30.0)
    ref = run(df, strat(), config, news=news, slippage=1)
    assert any(f.fill_type is FillType.SESSION_CLOSE_FLATTEN for f in ref.fills)
    assert {x.reason for x in ref.rejections} >= {R.REASON_AFTER_CLOSE, R.REASON_NEWS_WINDOW}

    s = EngineStepper(symbol="MNQ", contracts=load_contracts(), prop_rules_config=config,
                      sessions_config=load_sessions(), slippage_ticks=1, strategy=strat(), news_events=news)
    pos, k = 0, 0
    while pos < len(df):
        n = sizes[k % len(sizes)]
        s.append(df.iloc[pos:pos + n])
        s.run()
        pos, k = pos + n, k + 1
    assert s.portfolio.fills == ref.fills
    assert s.rejections == ref.rejections
    assert s.equity_log == ref.equity_log
    assert s.finalize() == ref.combine
