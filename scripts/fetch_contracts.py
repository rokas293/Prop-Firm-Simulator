"""Download per-contract MNQ/MES 1-minute bars from Databento (GLBX.MDP3, ohlcv-1m), issue #47.

By default this only asks Databento what the download would cost and stops: nothing is downloaded and nothing
is billed. `--download` shows the same costs, asks you to confirm, then downloads.

The API key is read from the DATABENTO_API_KEY environment variable and nowhere else. It is never printed.

    uv sync --frozen --extra dev --extra viz --extra research --extra fetch
    .venv/Scripts/python.exe scripts/fetch_contracts.py              # costs only
    .venv/Scripts/python.exe scripts/fetch_contracts.py --download

The range defaults to that of the current bar files (their timestamps only are read). Each contract is
requested from 45 days before the previous quarterly expiry (so it overlaps the contract it takes over from,
which a volume-based roll needs) to its own expiry.

Output, all in the git-ignored data folder (the data is licensed; never commit it):
    contracts/raw/<SYMBOL>_<start>_<end>.dbn.zst   exactly what Databento sent
    contracts/<ROOT>/<SYMBOL>.parquet              the same bars in the loader's schema
A file that already exists is not requested again, so an interrupted run can be repeated without paying twice.
"""
from __future__ import annotations

import argparse
import datetime as dt
import itertools
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from propbt.config import data_dir, load_data_paths
from propbt.data.loader import validate_schema

KEY_ENV = "DATABENTO_API_KEY"
DATASET = "GLBX.MDP3"
SCHEMA = "ohlcv-1m"
ROOTS = ("MNQ", "MES")
MONTH_CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}
LEAD_DAYS = 45
COLUMNS = ("open", "high", "low", "close", "volume")


@dataclass(frozen=True)
class Request:
    root: str
    symbol: str          # raw symbol, e.g. MNQU1 (September 2021)
    expiry: dt.date      # third Friday; CME moves it a day earlier on a holiday, which `end` still covers
    start: dt.date       # inclusive
    end: dt.date         # exclusive

    def query(self) -> dict:
        return {
            "dataset": DATASET, "schema": SCHEMA, "symbols": [self.symbol], "stype_in": "raw_symbol",
            "start": self.start.isoformat(), "end": self.end.isoformat(),
        }

    def raw_path(self, out: Path) -> Path:
        return out / "raw" / f"{self.symbol}_{self.start}_{self.end}.dbn.zst"

    def parquet_path(self, out: Path) -> Path:
        return out / self.root / f"{self.symbol}.parquet"


def third_friday(year: int, month: int) -> dt.date:
    first = dt.date(year, month, 1)
    return first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14)


def plan_requests(root: str, start: dt.date, end: dt.date) -> list[Request]:
    """Every quarterly contract that is front, or about to be, somewhere in [start, end)."""
    expiries = [(third_friday(y, m), y, m) for y in range(start.year - 1, end.year + 2) for m in MONTH_CODES]
    requests = []
    for (previous, _, _), (expiry, year, month) in itertools.pairwise(expiries):
        first = max(start, previous - dt.timedelta(days=LEAD_DAYS))
        last = min(end, expiry + dt.timedelta(days=1))
        if first < last:
            requests.append(Request(root, f"{root}{MONTH_CODES[month]}{year % 10}", expiry, first, last))
    return requests


def current_range(roots: Sequence[str]) -> tuple[dt.date, dt.date]:
    """(first date, day after the last date) of the existing bar files. Reads their timestamps only."""
    paths = load_data_paths()
    stamps = [pd.read_parquet(paths[r], columns=[]).index for r in roots]
    return min(s.min() for s in stamps).date(), max(s.max() for s in stamps).date() + dt.timedelta(days=1)


def to_bars(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    """A Databento ohlcv frame as the loader expects bars: UTC `ts_event` index and the five columns."""
    if len(frame) == 0:
        raise ValueError(f"{symbol}: Databento returned no bars")
    bars = frame.loc[:, list(COLUMNS)].astype({c: "float64" for c in COLUMNS[:4]} | {"volume": "uint64"})
    bars.index = pd.DatetimeIndex(frame.index).tz_convert("UTC").rename("ts_event")
    bars = bars.sort_index()
    if bars.index.has_duplicates:
        raise ValueError(f"{symbol}: duplicate timestamps -- more than one instrument under this symbol?")
    validate_schema(bars, symbol=symbol)
    return bars


def _read_dbn(path: Path) -> pd.DataFrame:
    import databento

    return databento.DBNStore.from_file(path).to_df()


def costs(client, requests: Sequence[Request], out: Path) -> list[float]:
    """Dollar cost of each request; 0 for one whose raw file is already here."""
    return [0.0 if r.raw_path(out).exists() else float(client.metadata.get_cost(**r.query())) for r in requests]


def download(client, request: Request, out: Path, read: Callable[[Path], pd.DataFrame] = _read_dbn) -> int:
    """Fetch one contract (unless its raw file is here) and write its parquet. Returns the bar count."""
    raw = request.raw_path(out)
    if not raw.exists():
        raw.parent.mkdir(parents=True, exist_ok=True)
        partial = raw.with_name(raw.name + ".partial")
        partial.unlink(missing_ok=True)
        client.timeseries.get_range(**request.query(), path=partial)
        partial.replace(raw)    # only a finished download takes the real name
    bars = to_bars(read(raw), request.symbol)
    target = request.parquet_path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    bars.to_parquet(target)
    return len(bars)


def _client():
    try:
        import databento
    except ImportError:
        sys.exit("The databento package is not installed: uv sync --frozen --extra dev --extra viz --extra research --extra fetch")
    return databento.Historical()    # reads DATABENTO_API_KEY itself


def main(argv: Sequence[str] | None = None, client=None, confirm: Callable[[str], str] = input) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--download", action="store_true", help="download after showing the cost (default: cost only)")
    parser.add_argument("--start", type=dt.date.fromisoformat, help="first date (default: the current files')")
    parser.add_argument("--end", type=dt.date.fromisoformat, help="day after the last date (default: the current files')")
    parser.add_argument("--root", action="append", choices=ROOTS, help="MNQ or MES (default: both)")
    parser.add_argument("--out", type=Path, help="output folder (default: <data dir>/contracts)")
    args = parser.parse_args(argv)

    if not os.environ.get(KEY_ENV):
        print(f"Set {KEY_ENV} first. The key is read from the environment only.", file=sys.stderr)
        return 2
    roots = args.root or list(ROOTS)
    start, end = args.start, args.end
    if start is None or end is None:
        first, last = current_range(roots)
        start, end = start or first, end or last
    out = args.out or data_dir() / "contracts"

    requests = [r for root in roots for r in plan_requests(root, start, end)]
    client = client or _client()
    prices = costs(client, requests, out)

    print(f"{DATASET} {SCHEMA}, {start} to {end} (end excluded)\n")
    print(f"{'contract':10}{'from':12}{'to':12}{'cost USD':>10}")
    for request, price in zip(requests, prices, strict=True):
        note = "  already downloaded" if request.raw_path(out).exists() else ""
        print(f"{request.symbol:10}{request.start!s:12}{request.end!s:12}{price:10.4f}{note}")
    print(f"\n{len(requests)} contracts, total ${sum(prices):.4f}")

    if not args.download:
        print("Nothing downloaded. Re-run with --download to fetch.")
        return 0
    try:
        answer = confirm(f"Download and be billed about ${sum(prices):.2f}? Type yes: ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "yes":
        print("Nothing downloaded.")
        return 1
    for request in requests:
        print(f"{request.symbol}: {download(client, request, out)} bars", flush=True)
    print(f"Written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
