"""Read the trade list of a TradingView Strategy Tester export (XLSX or CSV).

TradingView writes times in the CHART's timezone and does not say which, so the caller must. XLSX is
read with the standard library (a zip of XML), so no spreadsheet package is needed.

An export holds trade prices derived from licensed bars: keep it in the git-ignored `data/` folder.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd

_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_EXCEL_EPOCH = pd.Timestamp("1899-12-30")

COLUMNS = ["trade_no", "side", "qty", "entry_ts", "entry_price", "exit_ts", "exit_price", "exit_signal",
           "commission", "net_pnl"]


def _xlsx_sheet(path: Path, name: str) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        def xml(member: str):
            return ElementTree.fromstring(z.read(member))

        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in si.iter(f"{_MAIN}t")) for si in xml("xl/sharedStrings.xml")]
        targets = {r.get("Id"): r.get("Target") for r in xml("xl/_rels/workbook.xml.rels")}
        sheets = {s.get("name"): targets[s.get(_REL_ID)] for s in xml("xl/workbook.xml").iter(f"{_MAIN}sheet")}
        if name not in sheets:
            raise ValueError(f"{path.name} has no sheet {name!r}; it has {sorted(sheets)}")
        member = sheets[name].lstrip("/")
        rows = []
        for row in xml(member if member.startswith("xl/") else f"xl/{member}").iter(f"{_MAIN}row"):
            cells = {}
            for c in row.iter(f"{_MAIN}c"):
                column = "".join(ch for ch in c.get("r") if ch.isalpha())
                kind, value = c.get("t"), c.find(f"{_MAIN}v")
                if kind == "inlineStr":
                    cells[column] = "".join(t.text or "" for t in c.iter(f"{_MAIN}t"))
                elif value is None:
                    cells[column] = None
                elif kind == "s":
                    cells[column] = shared[int(value.text)]
                elif kind == "str":
                    cells[column] = value.text
                else:
                    cells[column] = float(value.text)
            rows.append(cells)
    header = rows[0]
    return pd.DataFrame([{header[k]: r.get(k) for k in header} for r in rows[1:]])


def _column(raw: pd.DataFrame, prefix: str) -> pd.Series:
    """A money column is suffixed with the account currency: "Price USD", "Net PnL USD"."""
    found = [c for c in raw.columns if c.startswith(prefix)]
    if not found:
        raise ValueError(f"the trade list has no {prefix.strip()!r} column; it has {list(raw.columns)}")
    return raw[found[0]]


def read_trades(path: str | Path, chart_timezone: str) -> pd.DataFrame:
    """One row per round trip, times in UTC. `entry_ts`/`exit_ts` are the OPEN time of the chart bar
    the fill happened in."""
    path = Path(path)
    if path.suffix.lower() == ".xlsx":
        raw = _xlsx_sheet(path, "Trades")
        when = _EXCEL_EPOCH + pd.to_timedelta(raw["Date and time"].astype(float), unit="D")
        when = when.dt.round("min")
    else:
        raw = pd.read_csv(path, encoding="utf-8-sig")
        when = pd.to_datetime(raw["Date and time"])
    rows = pd.DataFrame({
        "trade_no": raw["Trade number"].astype(int),
        "type": raw["Type"].str.lower(),
        "signal": raw["Signal"].astype(str),
        "ts": when.dt.tz_localize(chart_timezone).dt.tz_convert("UTC"),
        "price": _column(raw, "Price ").astype(float),
        "qty": _column(raw, "Size (qty)").astype(float),
        "commission": _column(raw, "Commission ").astype(float),
        "net_pnl": _column(raw, "Net PnL ").astype(float),
    })
    entries = rows[rows["type"].str.startswith("entry")].set_index("trade_no")
    exits = rows[rows["type"].str.startswith("exit")].set_index("trade_no")
    both = entries.index.intersection(exits.index)     # an open trade has no exit row
    entries, exits = entries.loc[both], exits.loc[both]
    out = pd.DataFrame({
        "trade_no": both,
        "side": entries["type"].str.split().str[-1].values,
        "qty": entries["qty"].values,
        "entry_ts": entries["ts"].values,
        "entry_price": entries["price"].values,
        "exit_ts": exits["ts"].values,
        "exit_price": exits["price"].values,
        "exit_signal": exits["signal"].values,
        "commission": exits["commission"].values,
        "net_pnl": exits["net_pnl"].values,
    }, columns=COLUMNS)
    for column in ("entry_ts", "exit_ts"):
        out[column] = pd.to_datetime(out[column], utc=True)
    return out.sort_values("entry_ts").reset_index(drop=True)
