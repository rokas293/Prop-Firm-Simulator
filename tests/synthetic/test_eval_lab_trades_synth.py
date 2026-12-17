"""An imported trade list end to end on the synthetic market: reconciliation, refusals, parity of the scripted
exit against the real engine, and a job. The export is written from the synthetic bars, in TradingView's columns."""
from __future__ import annotations

import itertools
import os

import pandas as pd
import pytest

from propbt.data.loader import load_ohlcv
from propbt.eval_lab import job, parity, store, trades
from propbt.eval_lab.grid import GridSpec, validate
from propbt.eval_lab.strategies import get_strategy
from propbt.research.pass_lab.guard import OutOfSampleRefused

pytestmark = pytest.mark.synthetic
TZ = "America/New_York"
BAR_MINUTES = 5
# (entry ET, exit ET, side): 5-minute chart bars. The second day holds a reversal and a same-bar trade.
TIMES = (("10:00", "10:20", "long"), ("10:20", "10:40", "short"), ("11:00", "11:00", "long"),
         ("13:00", "15:00", "short"))


@pytest.fixture(scope="module")
def bars(synthetic_env) -> pd.DataFrame:
    return load_ohlcv("MNQ")


def _days(bars) -> list:
    et = bars.index.tz_convert(TZ)
    days = sorted({d for d, h in zip(et.date, et.hour, strict=True) if h == 10 and d.year < 2025})
    return days[1:-12]


def _rows(bars) -> list[dict]:
    """One dict per trade: ET times, side and the prices our own bars give."""
    out = []
    for n, day in enumerate(_days(bars)):
        for entry, exit_, side in TIMES[: 1 + n % len(TIMES)]:
            start = pd.Timestamp(f"{day} {entry}", tz=TZ)
            end = pd.Timestamp(f"{day} {exit_}", tz=TZ)
            held = bars.loc[start.tz_convert("UTC"): (end + pd.Timedelta(minutes=BAR_MINUTES - 1)).tz_convert("UTC")]
            first = bars.loc[start.tz_convert("UTC"): (start + pd.Timedelta(minutes=BAR_MINUTES - 1)).tz_convert("UTC")]
            if len(held) < 2 or not len(first):
                continue
            out.append({"entry": start, "exit": end, "side": side, "in": held["open"].iloc[0],
                        "out": held["close"].iloc[-1]})
    for row, following in itertools.pairwise(out):
        if row["exit"] == following["entry"]:     # a reversal: TradingView fills both at that bar's open
            row["out"] = following["in"]
    return out


def _export(path, rows, shift: float = 0.0) -> None:
    lines = []
    for number, row in enumerate(rows, 1):
        for kind, when, price in (("Entry", row["entry"], row["in"]), ("Exit", row["exit"], row["out"])):
            if kind == "Exit":
                price += shift if row["side"] == "long" else -shift
            lines.append({"Trade number": number, "Type": f"{kind} {row['side']}",
                          "Date and time": when.strftime("%Y-%m-%d %H:%M"), "Signal": kind, "Price USD": price,
                          "Size (qty)": 1, "Commission USD": 0, "Net PnL USD": 0})
    pd.DataFrame(lines).to_csv(path, index=False)


@pytest.fixture(scope="module")
def lab(synthetic_env, tmp_path_factory):
    directory = tmp_path_factory.mktemp("eval_lab")
    saved, starts = os.environ.get("PROPBT_EVAL_LAB_DIR"), parity.SAMPLE_STARTS
    os.environ["PROPBT_EVAL_LAB_DIR"] = str(directory)
    parity.SAMPLE_STARTS = 4
    try:
        yield directory
    finally:
        parity.SAMPLE_STARTS = starts
        if saved is None:
            del os.environ["PROPBT_EVAL_LAB_DIR"]
        else:
            os.environ["PROPBT_EVAL_LAB_DIR"] = saved


@pytest.fixture(scope="module")
def imported(lab, bars, tmp_path_factory) -> dict:
    path = tmp_path_factory.mktemp("export") / "list.csv"
    _export(path, _rows(bars))
    return trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)


def test_an_import_is_reconciled_on_our_bars(imported, bars):
    report = imported["reconciliation"]
    assert report["accepted"] and report["trades"] == len(_rows(bars))
    assert report["reversals_closed_early"] > 0
    # every trade that is not a reversal matches exactly; a reversal differs by the gap from the minute's close
    # to the next one's open, which is where TradingView filled it
    rows, stored = _rows(bars), trades.load_manifest(imported["id"])["trades"]
    reversal = [a["exit"] == b["entry"] for a, b in itertools.pairwise(rows)] + [False]
    off = [abs(t["our_points"] - t["their_points"]) for t, moved in zip(stored, reversal, strict=True) if not moved]
    assert max(off) == pytest.approx(0, abs=1e-6)
    assert trades.list_imports()[0]["id"] == imported["id"]


def test_prices_that_do_not_reconcile_are_refused(lab, bars, tmp_path):
    path = tmp_path / "off.csv"
    _export(path, _rows(bars), shift=40.0)
    with pytest.raises(trades.ImportRefused) as refused:
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)
    assert refused.value.report["share_within"] < 0.9


def test_a_trade_outside_in_sample_is_refused_not_trimmed(lab, bars, tmp_path):
    late = {"entry": pd.Timestamp("2024-10-14 10:00", tz=TZ), "exit": pd.Timestamp("2024-10-14 10:05", tz=TZ),
            "side": "long", "in": 1.0, "out": 1.0}
    path = tmp_path / "late.csv"
    _export(path, [*_rows(bars)[:3], late])
    with pytest.raises(OutOfSampleRefused):
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)


def test_overlapping_trades_and_times_without_bars_are_refused(lab, bars, tmp_path):
    first = _rows(bars)[0]
    overlap = {**first, "entry": first["entry"] + pd.Timedelta(minutes=5)}
    path = tmp_path / "overlap.csv"
    _export(path, [first, overlap])
    with pytest.raises(trades.ImportRefused, match="overlap"):
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)
    weekend = {**first, "entry": pd.Timestamp("2024-02-03 10:00", tz=TZ),
               "exit": pd.Timestamp("2024-02-03 10:05", tz=TZ)}
    _export(path, [weekend])
    with pytest.raises(trades.ImportRefused, match="no bar"):
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)


def _spec(imported) -> GridSpec:
    return validate(GridSpec(
        strategy=imported["strategy"], symbol="MNQ", data_version=1, contracts=(2, 40), max_trades=(1, 4),
        profit_stop=(None, 200.0), dll_on=(True, False), consistency=(0.55,), horizon_days=10,
    ), get_strategy(imported["strategy"]))


def test_the_replayed_list_has_parity_with_the_engine_and_runs_as_a_job(imported):
    certificate = parity.run(_spec(imported), log=lambda _: None, limit=2)
    assert certificate["mismatch_examples"] == []
    assert certificate["clean"], certificate["not_covered"]
    assert certificate["attempts_showing"]["n_exit"]
    state = job.run(_spec(imported), log=lambda _: None, limit=2)
    assert state["status"] == "done"
    document = store.read_json(job.find(state["id"]) / "results.json")
    assert document["n_nominal"] == 16 and document["configs"][0]["contracts"] == 2


def test_contracts_over_the_accounts_cap_are_refused(imported):
    spec = validate(GridSpec(strategy=imported["strategy"], symbol="MNQ", data_version=1, contracts=(51,),
                             horizon_days=10), get_strategy(imported["strategy"]))
    with pytest.raises((ValueError, parity.NoCertificate)):
        job.run(spec, log=lambda _: None)


def test_an_import_runs_only_on_the_symbol_and_version_it_was_read_on(imported):
    strategy = get_strategy(imported["strategy"])
    with pytest.raises(ValueError, match="was imported on"):
        strategy._check("MES", 1)


# ---- level mode: fills on the exported levels inside the bar -------------------------------------------------------
# One trade a day on the synthetic bars. The entry is a stop at the high (long) or low (short) of the third minute of
# the 10:00 chart bar; the exit is a target, a stop, or a level reached before the 15:00 chart bar (a time exit).
# Everything expected here is derived from the minutes with plain loops, not from the code under test.

KINDS = ("target", "stop", "time")


def _first(minutes, start, stop, reached):
    for k in range(start, stop):
        if reached(k):
            return k
    return None


def _level_rows(bars, planted: str | None = None, only: int | None = None) -> list[dict]:
    """`only`: plant just the n-th day's trade (the first usable one when it is 0), not every one."""
    days = list(enumerate(_days(bars)))
    if only is not None:
        only = next(n for n, day in days if _level_row(n, day, bars, None) is not None)
    found = (_level_row(n, day, bars, planted if only in (None, n) else None) for n, day in days)
    return [row for row in found if row is not None]


def _level_row(n: int, day, bars, planted: str | None) -> dict | None:
    t0 = pd.Timestamp(f"{day} 09:59", tz=TZ).tz_convert("UTC")
    t1 = pd.Timestamp(f"{day} 15:10", tz=TZ).tz_convert("UTC")
    d = bars.loc[t0:t1]
    if len(d) != 312 or d.index[1] != pd.Timestamp(f"{day} 10:00", tz=TZ).tz_convert("UTC"):
        return None
    h, lo, o, c = (d[k].to_numpy() for k in ("high", "low", "open", "close"))

    def stop_entry(long: bool):
        """The first minute of the chart bar (minutes 1-5) that makes a new extreme beyond the prior close."""
        for m in range(1, 6):
            if long and h[m] > c[0] and (m == 1 or h[m] > h[1:m].max()):
                return m, float(h[m])
            if not long and lo[m] < c[0] and (m == 1 or lo[m] < lo[1:m].min()):
                return m, float(lo[m])
        return None

    long = n % 2 == 0
    found = stop_entry(long)
    if found is None:
        long, found = not long, stop_entry(not long)
    if found is None:
        return None
    m0, level = found
    side = "long" if long else "short"
    if planted == "unreached":                                 # one tick beyond anything the 5 minutes reached
        level = float(h[1:6].max() + 0.25 if long else lo[1:6].min() - 0.25)
    kind = KINDS[n % 3]
    if kind == "time":
        exit_level = float(o[301])                              # 15:00
        earlier = _first(d, m0, 301, lambda i: (h[i] >= exit_level) if exit_level >= level else (lo[i] <= exit_level))
        if earlier is None:
            return None
        exit_start, exit_fill = pd.Timestamp(f"{day} 15:00", tz=TZ), float(c[300])
        expected = {"kind": "time", "exit_minute": d.index[300], "exit_fill": exit_fill, "exit_level": None}
    else:
        if (kind == "target") == long:       # long target and short stop go up; the others go down
            k = _first(d, m0 + 6, 200, lambda i: h[i] > h[m0:i].max())
            exit_level = None if k is None else float(h[k])
        else:
            k = _first(d, m0 + 6, 200, lambda i: lo[i] < lo[m0:i].min())
            exit_level = None if k is None else float(lo[k])
        if k is None:
            return None
        offset = (d.index[k] - pd.Timestamp(f"{day} 10:00", tz=TZ).tz_convert("UTC")).total_seconds() // 60
        exit_start = pd.Timestamp(f"{day} 10:00", tz=TZ) + pd.Timedelta(minutes=int(offset // 5 * 5))
        expected = {"kind": kind, "exit_minute": d.index[k], "exit_fill": exit_level, "exit_level": exit_level}
    return {"entry": pd.Timestamp(f"{day} 10:00", tz=TZ), "exit": exit_start, "side": side, "in": level,
            "out": exit_level if exit_level is not None else float(o[301]),
            "entry_minute": d.index[m0], **expected}


@pytest.fixture(scope="module")
def level_rows(bars) -> list[dict]:
    rows = _level_rows(bars)
    assert {r["kind"] for r in rows} == set(KINDS) and len(rows) >= 8, "the synthetic days should cover every kind"
    return rows


@pytest.fixture(scope="module")
def level_imported(lab, level_rows, tmp_path_factory) -> dict:
    path = tmp_path_factory.mktemp("level_export") / "levels.csv"
    _export(path, level_rows)
    return trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)


def test_auto_reads_the_prices_and_says_which_mode_it_used(imported, level_imported):
    assert imported["fill_mode"] == "bar" and imported["reconciliation"]["fill_mode_used"] == "bar"
    assert imported["reconciliation"]["mode_evidence"]["entries_at_bar_open"] >= trades.BAR_MODE_SHARE
    report = level_imported["reconciliation"]
    assert level_imported["fill_mode"] == "level" and report["fill_mode_requested"] == "auto"
    assert report["fill_mode_used"] == "level" and report["mode_evidence"]["entries_at_bar_open"] < trades.BAR_MODE_SHARE


def test_each_level_fills_on_the_first_minute_that_reaches_it(level_imported, level_rows, bars):
    report = level_imported["reconciliation"]
    assert report["accepted"] and report["unmatched"] == [] and report["matched"]["matched"] == len(level_rows)
    stored = trades.load_manifest(level_imported["id"])["trades"]
    assert len(stored) == len(level_rows)
    for row, want in zip(stored, level_rows, strict=True):
        assert row["entry_ts_ns"] == want["entry_minute"].value and row["entry_level"] == want["in"]
        assert row["exit_kind"] == want["kind"] and row["exit_ts_ns"] == want["exit_minute"].value
        assert row["exit_level"] == want["exit_level"] and row["exit_fill"] == pytest.approx(want["exit_fill"])
        sign = 1 if want["side"] == "long" else -1
        assert row["our_points"] == pytest.approx(sign * (want["exit_fill"] - want["in"]))
        assert row["decision_ts_ns"] == row["entry_ts_ns"] - 60 * 10**9      # the order is placed a minute before it fills
    assert report["offsets"]["days_at_zero"] == report["offsets"]["days"]


def test_a_fill_before_its_level_was_reached_is_caught_on_the_stored_import(level_imported, bars):
    from propbt.eval_lab.level_fills import MinuteBars, lookahead_violations

    stored = trades.load_manifest(level_imported["id"])["trades"]
    frame = bars.loc[:"2024-10-13"]
    minutes = MinuteBars(frame.index.as_unit("ns").asi8, frame["open"].to_numpy(), frame["high"].to_numpy(),
                         frame["low"].to_numpy(), frame["close"].to_numpy())
    windows = {r["trade_no"]: (int((pd.Timestamp(r["entry_ts_ns"]).floor("5min")).value),
                               int((pd.Timestamp(r["entry_ts_ns"]).floor("5min") + pd.Timedelta(minutes=5)).value))
               for r in stored}
    assert lookahead_violations(minutes, stored, windows) == []
    early = [{**stored[0], "entry_ts_ns": stored[0]["entry_ts_ns"] - 2 * 60 * 10**9}]
    assert lookahead_violations(minutes, early, windows)


def test_levels_the_minutes_never_reached_are_unmatched_and_the_import_is_refused(lab, bars, tmp_path):
    path = tmp_path / "unreached.csv"
    _export(path, _level_rows(bars, planted="unreached"))
    before = list(trades.import_dir().glob("*.json"))
    with pytest.raises(trades.ImportRefused) as refused:
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES)
    report = refused.value.report
    assert report["fill_mode_used"] == "level" and report["matched"]["matched"] == 0
    assert report["unmatched_by_reason"] and set(report["unmatched_by_reason"]) <= {
        "entry level never reached in TradingView's bar"}
    assert list(trades.import_dir().glob("*.json")) == before


def test_an_explicit_mode_overrides_auto_and_is_reported(lab, bars, level_rows, tmp_path):
    path = tmp_path / "levels.csv"
    _export(path, level_rows)
    with pytest.raises(trades.ImportRefused) as refused:
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES, fill_mode="bar")
    assert refused.value.report["fill_mode_used"] == "bar" and refused.value.report["fill_mode_requested"] == "bar"
    again = tmp_path / "bars.csv"
    _export(again, _rows(bars))
    with pytest.raises(trades.ImportRefused) as refused:
        trades.import_trades(again, TZ, "MNQ", 1, BAR_MINUTES, fill_mode="level")
    assert refused.value.report["fill_mode_used"] == "level"
    with pytest.raises(trades.ImportRefused, match="fill_mode"):
        trades.import_trades(again, TZ, "MNQ", 1, BAR_MINUTES, fill_mode="open")


def test_a_level_import_has_parity_with_the_engine_stops_targets_and_time_exits(level_imported):
    certificate = parity.run(_spec(level_imported), log=lambda _: None, limit=2)
    assert certificate["mismatch_examples"] == []
    assert certificate["clean"], certificate["not_covered"]
    showing = certificate["attempts_showing"]
    assert showing["n_entries"] and showing["n_sl"] and showing["n_tp"] and showing["n_exit"]


# ---- unmatched trades: kept, flagged, credited at TradingView's prices -------------------------------------------------
# One entry level is planted a tick beyond anything its bar reached, so exactly one trade cannot be placed. It must not
# vanish: the manifest keeps it with TradingView's prices, both totals are reported, and the engine and the fast
# simulator credit it the same way. The fixture loosens the 5% / 10% limits so these tests do not hinge on the length
# of the synthetic list; the real limits have tests of their own.

LOOSE = {"max_share_of_trades": 1.0, "max_share_of_absolute_pnl": 1.0}


@pytest.fixture(scope="module")
def one_unmatched(lab, bars, tmp_path_factory):
    """The import with one unmatched trade, made under loosened limits that are put back before any test runs."""
    rows = _level_rows(bars, planted="unreached", only=0)
    path = tmp_path_factory.mktemp("unmatched_export") / "one.csv"
    _export(path, rows)
    saved = dict(trades.UNMATCHED_LIMITS)
    trades.UNMATCHED_LIMITS.update(LOOSE)
    try:
        imported = trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES, tolerance={"min_share_within": 0.5})
    finally:
        trades.UNMATCHED_LIMITS.clear()
        trades.UNMATCHED_LIMITS.update(saved)
    return rows, imported


def _tv_points(row: dict) -> float:
    return (1 if row["side"] == "long" else -1) * (row["out"] - row["in"])


def test_the_limits_are_five_percent_of_trades_and_ten_percent_of_absolute_pnl():
    assert trades.UNMATCHED_LIMITS == {"max_share_of_trades": 0.05, "max_share_of_absolute_pnl": 0.10}


def test_an_unmatched_trade_is_kept_flagged_and_carried_at_tradingviews_prices(one_unmatched):
    rows, imported = one_unmatched
    manifest = trades.load_manifest(imported["id"])
    assert len(manifest["trades"]) == len(rows) - 1 and len(manifest["unmatched_trades"]) == 1
    kept = manifest["unmatched_trades"][0]
    want = next(r for r in rows if r["in"] != next(m["entry_level"] for m in manifest["trades"][:1]) and
                abs(_tv_points(r) - kept["points"]) < 1e-9)
    assert kept["flag"] == "unmatched (TV prices)" and kept["reason"].startswith("entry level never reached")
    assert kept["points"] == pytest.approx(_tv_points(want)) and kept["entry_price"] == want["in"]
    assert kept["exit_price"] == want["out"] and kept["entry_ts_ns"] <= kept["exit_ts_ns"]
    report = imported["reconciliation"]
    assert report["unmatched"][0]["flag"] == "unmatched (TV prices)"
    assert "no path" in report["unmatched_note"] and "drawdown before its exit is not modelled" in report["unmatched_note"]


def test_the_report_gives_both_totals_and_the_unmatched_share(one_unmatched):
    rows, imported = one_unmatched
    report = imported["reconciliation"]
    theirs = [_tv_points(r) for r in rows]
    matched = report["totals"]["matched_only"]
    everything = report["totals"]["all_trades"]
    assert everything["trades"] == len(rows) and matched["trades"] == len(rows) - 1
    assert everything["tradingview_points"] == pytest.approx(sum(theirs))
    # the unmatched trade enters the all-trades total at TradingView's own points, so it moves neither side of the gap
    lone = report["unmatched"][0]["points"]
    assert everything["our_points"] == pytest.approx(matched["our_points"] + lone)
    assert everything["difference_points"] == pytest.approx(matched["difference_points"])
    assert matched["tradingview_points"] == pytest.approx(sum(theirs) - lone)
    share = report["unmatched_share"]
    assert share["trades"] == 1 and share["of_trades"] == pytest.approx(1 / len(rows))
    assert share["absolute_points"] == pytest.approx(abs(lone))
    assert share["of_absolute_pnl"] == pytest.approx(abs(lone) / sum(abs(t) for t in theirs))
    assert share["net_points"] == pytest.approx(lone) and report["accepted"]


def test_too_many_unmatched_trades_by_count_or_by_pnl_are_refused(lab, bars, tmp_path):
    path = tmp_path / "one.csv"
    _export(path, _level_rows(bars, planted="unreached", only=0))
    saved = dict(trades.UNMATCHED_LIMITS)
    try:
        trades.UNMATCHED_LIMITS.update(LOOSE)
        for key, text in (("max_share_of_trades", "of trades are unmatched"),
                          ("max_share_of_absolute_pnl", "of the absolute P&L")):
            trades.UNMATCHED_LIMITS.update(LOOSE | {key: 0.001})
            with pytest.raises(trades.ImportRefused, match="too many unmatched") as refused:
                trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES, tolerance={"min_share_within": 0.5})
            assert text in str(refused.value) and refused.value.report["unmatched_share"]["over_limit"]
    finally:
        trades.UNMATCHED_LIMITS.clear()
        trades.UNMATCHED_LIMITS.update(saved)


def test_at_the_real_limits_one_unmatched_trade_in_sixteen_is_refused_and_so_is_a_list_of_them(lab, bars, tmp_path):
    rows = _level_rows(bars, planted="unreached", only=0)
    assert trades.UNMATCHED_LIMITS == {"max_share_of_trades": 0.05, "max_share_of_absolute_pnl": 0.10}
    assert 1 / len(rows) > 0.05, "the list is short enough that one trade is over the count limit"
    path = tmp_path / "one.csv"
    _export(path, rows)
    with pytest.raises(trades.ImportRefused, match="too many unmatched") as refused:
        trades.import_trades(path, TZ, "MNQ", 1, BAR_MINUTES, tolerance={"min_share_within": 0.5})
    share = refused.value.report["unmatched_share"]
    assert share["trades"] == 1 and share["of_trades"] == pytest.approx(1 / len(rows))
    assert any("of trades are unmatched" in text for text in share["over_limit"])
    every = tmp_path / "all.csv"
    _export(every, _level_rows(bars, planted="unreached"))
    with pytest.raises(trades.ImportRefused, match="too many unmatched") as refused:
        trades.import_trades(every, TZ, "MNQ", 1, BAR_MINUTES)
    assert refused.value.report["unmatched_share"]["of_trades"] == 1.0
    assert not list(trades.import_dir().glob("*.json")) or all(
        trades.load_manifest(p.stem)["id"] != "" for p in trades.import_dir().glob("*.json"))


def test_credits_are_the_exported_points_less_our_costs_a_loser_at_entry_and_a_winner_at_exit(one_unmatched):
    from propbt.eval_lab.context import load_context
    from propbt.eval_lab.grid import configs
    from propbt.eval_lab.run import engine_credits, event_credits, rules_for

    _, imported = one_unmatched
    strategy, ctx = get_strategy(imported["strategy"]), load_context()
    kept = strategy.tv_priced_trades()[0]
    config = configs(_spec(imported))[0]
    spec = ctx.contracts["MNQ"]
    rules = rules_for(strategy, config, ctx.base_rules)
    cost = 2 * ctx.slippage_ticks * spec.tick_size
    for points in (kept["points"], -abs(kept["points"]) - 3.0, abs(kept["points"]) + 3.0):
        strategy.manifest["unmatched_trades"][0] = {**kept, "points": points}
        (ts, usd), = event_credits(strategy, config, spec, rules, ctx.slippage_ticks, None)
        by_hand = (points - cost) * spec.point_value * config.contracts - rules.commissions["MNQ"] * config.contracts
        assert usd == pytest.approx(by_hand)
        assert ts == (kept["entry_ts_ns"] if by_hand < 0 else kept["exit_ts_ns"])
        assert engine_credits([(ts, usd)]) == {ts: [usd]}
    strategy.manifest["unmatched_trades"][0] = kept


def test_a_list_with_unmatched_trades_has_parity_with_the_engine(one_unmatched):
    """The engine credits the trade through its own stepper; the simulator through the same bar's start balance."""
    _, imported = one_unmatched
    certificate = parity.run(_spec(imported), log=lambda _: None, limit=2)
    assert certificate["mismatch_examples"] == []
    assert certificate["clean"], certificate["not_covered"]
    showing = certificate["attempts_showing"]
    assert showing["trade_priced_from_export"] and showing["n_entries"] and showing["n_tp"]
