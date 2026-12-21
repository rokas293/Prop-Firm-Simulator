"""Compare the native A2 with its TradingView screen, trade by trade, IN-SAMPLE only.

    python -m propbt.research.a2_tv_compare --export data/tv_A2_MNQ.xlsx --tz Europe/Dublin

Two native runs, so the causes of a difference stay apart (as for A1):
  aligned  flat at 16:00, where the Pine script filled its "flat by 15:55" exit. aligned vs TradingView is bar size
           handling, the fill model and the data only.
  rules    the logged rule (flat 15:55).
Both run with the account's loss limits and target switched off. Costs are the same on both sides.

The comparison bar was fixed before the first native run (EXPERIMENT_LOG.md, "A2 native port"): outside roll weeks,
on days both traded, at least 95% the same direction and a median entry difference of at most 1 tick. Differences are
reported, not closed. Output goes to the git-ignored `reports/A2/`: it lists trade prices.
"""
from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path
from typing import Any

from propbt.config import PROJECT_ROOT, load_contracts, load_prop_rules
from propbt.data import versions
from propbt.research.a1 import limits_off
from propbt.research.a1_tv_compare import (
    _agreement_table,
    _table,
    _totals_table,
    agreement,
    ambiguous_bars,
    in_roll_week,
    native_frame,
    totals,
    tv_frame,
)
from propbt.research.a2 import run_a2
from propbt.research.pass_lab.guard import in_sample_cut, load_in_sample
from propbt.research.tv_export import read_trades
from propbt.strategy.overnight_sweep import (
    OvernightSweepConfig,
    load_overnight_sweep_config,
)

ALIGNED_FLAT_BY = "16:00"      # where the Pine script filled its "flat by 15:55" exit


def compare(export: Path, chart_timezone: str, data_version: int = 2, config: OvernightSweepConfig | None = None,
            out_dir: Path | None = None) -> dict[str, Any]:
    config = config or load_overnight_sweep_config()
    tick = load_contracts()[config.symbol].tick_size
    bars = load_in_sample(config.symbol, data_version=data_version)
    schedule = versions.roll_schedule(config.symbol, data_version)

    exported = read_trades(export, chart_timezone)
    inside = (exported["entry_ts"] < in_sample_cut()) & exported["entry_ts"].between(bars.index[0], bars.index[-1])
    tv = tv_frame(exported[inside])

    rules = limits_off(load_prop_rules())
    runs = {name: run_a2(bars, cfg, rules, roll_schedule=schedule) for name, cfg in (
        ("rules", config), ("aligned", dataclasses.replace(config, flat_by=ALIGNED_FLAT_BY)),
    )}
    frames = {"TradingView": tv, **{name: native_frame(r.trades) for name, r in runs.items()}}

    def outside_roll(f):
        return f[[not in_roll_week(d) for d in f["day"]]]

    def in_roll(f):
        return f[[in_roll_week(d) for d in f["day"]]]

    pairs = {
        "aligned vs TV, outside roll weeks": agreement(outside_roll(frames["aligned"]), outside_roll(tv), tick),
        "aligned vs TV, roll weeks": agreement(in_roll(frames["aligned"]), in_roll(tv), tick),
        "aligned vs TV, all": agreement(frames["aligned"], tv, tick),
        "rules vs aligned": agreement(frames["rules"], frames["aligned"], tick),
        "rules vs TV, all": agreement(frames["rules"], tv, tick),
    }
    head = pairs["aligned vs TV, outside roll weeks"]
    result: dict[str, Any] = {
        "pairs": pairs,
        "totals": {name: totals(f) for name, f in frames.items()},
        "tv_trades_dropped_outside_window": int((~inside).sum()),
        "ambiguous": {name: ambiguous_bars(r.trades, bars) for name, r in runs.items()},
        "double_reclaim_days": {name: len(r.double_reclaim_days) for name, r in runs.items()},
        "expectation_met": bool(head["direction"] >= 0.95 and head["entry_median"] <= tick + 1e-9),
    }
    result["report"] = "\n\n".join([
        "# A2: native engine vs TradingView screen (in-sample)",
        (f"{config.symbol}, {config.target_r:g}R, 1m native vs 5m TradingView, data version {data_version}. "
         f"TradingView trades outside the window (ignored): {result['tv_trades_dropped_outside_window']}. "
         f"Days one bar reclaimed both sides (no trade): {result['double_reclaim_days']}."),
        "## Totals by year", _totals_table(frames),
        "## Day-by-day agreement", _agreement_table(pairs),
        "## Native trades that rest on the assumed intrabar order",
        _table([[n, *a.values()] for n, a in result["ambiguous"].items()],
               ["run", "entry bar also hit the stop", "stop bar also hit the target"]),
        ("Expectation fixed in advance (aligned vs TV outside roll weeks: direction at least 95%, median entry "
         f"difference at most 1 tick): **{'met' if result['expectation_met'] else 'NOT met'}**."),
    ]) + "\n"

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "summary.md").write_text(result["report"], encoding="utf-8")
        for name in runs:
            frames[name].merge(tv, on="day", how="outer", suffixes=(f"_{name}", "_tv")).sort_values("day").to_csv(
                out_dir / f"days_{name}_vs_tv.csv", index=False)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--export", type=Path, required=True, help="the Strategy Tester export (XLSX or CSV)")
    parser.add_argument("--tz", required=True, help="the chart's timezone, e.g. Europe/Dublin")
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "reports" / "A2")
    args = parser.parse_args(argv)
    print(compare(args.export, args.tz, out_dir=args.out)["report"])
    print(f"written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
