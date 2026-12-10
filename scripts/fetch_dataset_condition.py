"""Ask Databento which days of our range it marks as not fully available (GLBX.MDP3), issue #47.

A free metadata call: nothing is downloaded or billed. The key is read from the DATABENTO_API_KEY environment
variable and nowhere else.

    .venv/Scripts/python.exe scripts/fetch_dataset_condition.py

Writes `<data dir>/contracts/dataset_condition.json` (every day Databento reports, with its condition), which
the version 2 check report reads.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from propbt.config import data_dir
from scripts.fetch_contracts import DATASET, KEY_ENV, ROOTS, _client, current_range

FILENAME = "dataset_condition.json"


def main(argv: Sequence[str] | None = None, client=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--start", type=dt.date.fromisoformat, help="first date (default: the current files')")
    parser.add_argument("--end", type=dt.date.fromisoformat, help="last date, included (default: the current files')")
    parser.add_argument("--out", type=Path, help="output file (default: <data dir>/contracts/" + FILENAME + ")")
    args = parser.parse_args(argv)

    if not os.environ.get(KEY_ENV):
        print(f"Set {KEY_ENV} first. The key is read from the environment only.", file=sys.stderr)
        return 2
    start, end = args.start, args.end
    if start is None or end is None:
        first, after_last = current_range(ROOTS)
        start, end = start or first, end or after_last - dt.timedelta(days=1)
    client = client or _client()
    days = client.metadata.get_dataset_condition(dataset=DATASET, start_date=start, end_date=end)

    out = args.out or data_dir() / "contracts" / FILENAME
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"dataset": DATASET, "start": start.isoformat(), "end": end.isoformat(), "days": days},
                              indent=1), encoding="utf-8")
    print(f"{DATASET} {start} to {end}: {dict(Counter(d['condition'] for d in days))}")
    for d in days:
        if d["condition"] != "available":
            print(f"  {d['date']}  {dt.date.fromisoformat(d['date']):%a}  {d['condition']}")
    print(f"Written to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
