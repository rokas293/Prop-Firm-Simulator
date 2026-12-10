"""The TradingView export reader and the comparison arithmetic, on made-up trades (no licensed data)."""
from __future__ import annotations

import datetime as dt
import zipfile

import pandas as pd
import pytest

from propbt.research.a1_tv_compare import agreement, in_roll_week, tv_frame
from propbt.research.tv_export import read_trades

HEADER = ["Trade number", "Type", "Date and time", "Signal", "Price USD", "Size (qty)", "Net PnL USD",
          "Commission USD"]
# Dublin is 5 h ahead of New York in July, but 4 h ahead on 2024-03-12 (the US has changed, Ireland not yet).
ROWS = [
    [1, "Exit short", "2024-07-09 21:00", "flat by 15:55", 90.0, 1, 18.7, 1.3],
    [1, "Entry short", "2024-07-09 14:50", "S", 100.0, 1, 18.7, 1.3],
    [2, "Exit long", "2024-03-12 14:05", "LX", 95.0, 1, -11.3, 1.3],
    [2, "Entry long", "2024-03-12 13:50", "L", 100.0, 1, -11.3, 1.3],
    [3, "Entry long", "2024-07-10 14:50", "L", 100.0, 1, 0.0, 0.65],     # still open: no exit row
]


def write_csv(path):
    pd.DataFrame(ROWS, columns=HEADER).to_csv(path, index=False, encoding="utf-8-sig")


def write_xlsx(path):
    """The smallest workbook shaped like TradingView's: a named "Trades" sheet, dates as Excel serials."""
    def cell(ref, value):
        if isinstance(value, str):
            return f'<c r="{ref}" t="inlineStr"><is><t>{value}</t></is></c>'
        return f'<c r="{ref}"><v>{value}</v></c>'

    def serial(text):
        return (pd.Timestamp(text) - pd.Timestamp("1899-12-30")) / pd.Timedelta(days=1)

    rows = [HEADER] + [[*r[:2], serial(r[2]), *r[3:]] for r in ROWS]
    body = "".join(
        f'<row r="{i}">' + "".join(cell(f"{chr(65 + j)}{i}", v) for j, v in enumerate(r)) + "</row>"
        for i, r in enumerate(rows, 1)
    )
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>'
                                      '<sheet name="Trades" sheetId="4" r:id="rId9"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId9" Target="worksheets/sheet4.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet4.xml", f'<worksheet xmlns="{main}"><sheetData>{body}</sheetData></worksheet>')


@pytest.mark.parametrize("suffix,write", [(".csv", write_csv), (".xlsx", write_xlsx)])
def test_reads_round_trips_in_the_charts_timezone(tmp_path, suffix, write):
    path = tmp_path / f"export{suffix}"
    write(path)
    got = read_trades(path, "Europe/Dublin")
    assert list(got["trade_no"]) == [2, 1]                          # by entry time; the open trade is left out
    assert list(got["side"]) == ["long", "short"]
    assert [t.tz_convert("America/New_York").strftime("%Y-%m-%d %H:%M") for t in got["entry_ts"]] == [
        "2024-03-12 09:50", "2024-07-09 09:50"]
    assert list(got["exit_price"]) == [95.0, 90.0]
    assert list(got["net_pnl"]) == [-11.3, 18.7]
    assert list(tv_frame(got)["reason"]) == ["stop", "flat"]


def frame(*rows):
    return pd.DataFrame(rows, columns=["day", "side", "entry_price", "exit_price", "reason", "net_pnl"])


def test_agreement_counts_days_directions_and_prices():
    d = [dt.date(2024, 7, n) for n in (8, 9, 10, 11)]
    a = frame((d[0], "long", 100.25, 90.0, "stop", -20.0), (d[1], "short", 100.0, 80.0, "target", 40.0),
              (d[2], "long", 100.0, 101.0, "flat", 1.0))
    b = frame((d[0], "long", 100.0, 90.0, "stop", -21.0), (d[1], "long", 100.0, 80.0, "target", 39.0),
              (d[3], "long", 100.0, 101.0, "flat", 2.0))
    m = agreement(a, b, tick=0.25)
    assert (m["days_either"], m["days_both"], m["only_a"], m["only_b"]) == (4, 2, 1, 1)
    assert (m["direction"], m["exit_reason"], m["entry_median"], m["entry_within_tick"]) == (0.5, 1.0, 0.25, 1.0)
    assert (m["pnl_a"], m["pnl_b"]) == (21.0, 20.0)


@pytest.mark.parametrize("day,expected", [
    ("2024-06-17", True), ("2024-06-21", True), ("2024-06-14", False), ("2024-06-24", False),
    ("2023-09-15", True), ("2024-07-19", False),
])
def test_roll_weeks_are_the_weeks_of_the_quarterly_third_fridays(day, expected):
    assert in_roll_week(dt.date.fromisoformat(day)) is expected
