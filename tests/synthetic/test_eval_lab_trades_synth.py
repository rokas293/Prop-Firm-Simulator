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
