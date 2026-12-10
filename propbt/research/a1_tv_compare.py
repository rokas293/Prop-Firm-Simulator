"""Compare the native A1 with its TradingView screen, trade by trade, IN-SAMPLE only.

    python -m propbt.research.a1_tv_compare --export data/tv_A1_MNQ.xlsx --tz Europe/Dublin

Two native runs, so the causes of a difference stay apart:
  aligned  the Pine script's timing (orders from 09:50, last entry bar 11:30, flat at 16:00).
           aligned vs TradingView is bar size (1m vs 5m), fill model and data only.
  rules    the logged rule (09:45, 11:30, 15:55). rules vs aligned is what the Pine timing cost.
Both run with the account's loss limits and target switched off, so neither stops early.

Costs are the same on both sides ($0.65 a side, 1 tick on stop and market fills).
Output goes to the git-ignored `reports/A1/`: it lists trade prices.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
from pathlib import Path

import pandas as pd

from propbt.config import PROJECT_ROOT, load_contracts, load_prop_rules
from propbt.engine.events import FillType
from propbt.research.a1 import limits_off, run_a1
from propbt.research.pass_lab.guard import in_sample_cut, load_in_sample
from propbt.research.tv_export import read_trades
from propbt.strategy.opening_range import OpeningRangeConfig, load_opening_range_config

ET = "America/New_York"
ALIGNED = {"window_start": "09:50", "window_end": "11:35", "flat_by": "16:00"}
_REASONS = {FillType.STOP_LOSS: "stop", FillType.TAKE_PROFIT: "target", FillType.SESSION_CLOSE_FLATTEN: "flat"}


def in_roll_week(day: dt.date) -> bool:
    """The Monday-to-Friday holding a quarterly expiry (the third Friday of Mar/Jun/Sep/Dec)."""
    if day.month not in (3, 6, 9, 12):
        return False
    first = day.replace(day=1)
    third_friday = first + dt.timedelta(days=(4 - first.weekday()) % 7 + 14)
    return 0 <= (third_friday - day).days <= 4


def native_frame(trades) -> pd.DataFrame:
    return pd.DataFrame(
        [{
            "day": t.entry_ts.tz_convert(ET).date(), "side": t.side.value, "entry_ts": t.entry_ts,
            "entry_price": t.entry_price, "exit_price": t.exit_price, "reason": _REASONS[t.exit_type],
            "net_pnl": t.realized_pnl,
        } for t in trades],
        columns=["day", "side", "entry_ts", "entry_price", "exit_price", "reason", "net_pnl"],
    )


def tv_frame(trades: pd.DataFrame) -> pd.DataFrame:
    flat = trades["exit_signal"].str.lower().str.startswith("flat")
    reason = pd.Series("stop", index=trades.index).mask(trades["net_pnl"] > 0, "target").mask(flat, "flat")
    out = trades[["side", "entry_ts", "entry_price", "exit_price", "net_pnl"]].copy()
    out["day"] = trades["entry_ts"].dt.tz_convert(ET).dt.date
    out["reason"] = reason
    return out[["day", "side", "entry_ts", "entry_price", "exit_price", "reason", "net_pnl"]]


def profit_factor(pnl: pd.Series) -> float:
    lost = -pnl[pnl < 0].sum()
    return float(pnl[pnl > 0].sum() / lost) if lost else float("nan")


def totals(trades: pd.DataFrame) -> dict[str, float]:
    pnl = trades["net_pnl"]
    return {"trades": len(pnl), "net": float(pnl.sum()), "pf": profit_factor(pnl),
            "win": float((pnl > 0).mean()) if len(pnl) else float("nan")}


def agreement(a: pd.DataFrame, b: pd.DataFrame, tick: float) -> dict[str, float]:
    """Day-by-day agreement of two trade lists (at most one trade a day each). Price differences are
    over the days on which both traded the same direction."""
    both = a.merge(b, on="day", suffixes=("_a", "_b"))
    days = len(set(a["day"]) | set(b["day"]))
    same = both[both["side_a"] == both["side_b"]]
    exits = same[same["reason_a"] == same["reason_b"]]
    out: dict[str, float] = {
        "days_either": days, "days_both": len(both),
        "pct_both": len(both) / days if days else float("nan"),
        "only_a": len(set(a["day"]) - set(b["day"])), "only_b": len(set(b["day"]) - set(a["day"])),
        "direction": len(same) / len(both) if len(both) else float("nan"),
        "exit_reason": len(exits) / len(same) if len(same) else float("nan"),
    }
    for name, frame in (("entry", same), ("exit", exits)):
        diff = (frame[f"{name}_price_a"] - frame[f"{name}_price_b"]).abs()
        out[f"{name}_median"] = float(diff.median()) if len(diff) else float("nan")
        out[f"{name}_p90"] = float(diff.quantile(0.9)) if len(diff) else float("nan")
        out[f"{name}_within_tick"] = float((diff <= tick + 1e-9).mean()) if len(diff) else float("nan")
    out["pnl_a"], out["pnl_b"] = float(a["net_pnl"].sum()), float(b["net_pnl"].sum())
    return out


def ambiguous_bars(trades, bars: pd.DataFrame) -> dict[str, int]:
    """Native trades whose result rests on the assumed intrabar order."""
    entry_bar_stop = stop_and_target = 0
    for t in trades:
        sign = t.side.sign
        entry, last = bars.loc[t.entry_ts], bars.loc[t.exit_ts]
        entry_bar_stop += sign * ((entry["low"] if sign == 1 else entry["high"]) - t.sl_price) <= 0
        if t.exit_type is FillType.STOP_LOSS:
            stop_and_target += sign * ((last["high"] if sign == 1 else last["low"]) - t.tp_price) >= 0
    return {"entry_bar_also_hit_stop": int(entry_bar_stop), "bar_hit_stop_and_target": int(stop_and_target)}


def days_with_a_range(bars: pd.DataFrame, config: OpeningRangeConfig) -> set:
    et = bars.index.tz_convert(ET)
    minute = et.hour * 60 + et.minute
    return set(et[(minute >= 9 * 60 + 30) & (minute < config.range_end_minute)].date)


def _table(rows, header) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(str(v) for v in r) + " |" for r in rows])


def _agreement_table(pairs: dict[str, dict[str, float]]) -> str:
    def pct(v):
        return f"{v:.1%}"

    rows = [
        ("days either / both traded", lambda m: f"{m['days_either']} / {m['days_both']} ({pct(m['pct_both'])})"),
        ("only first / only second", lambda m: f"{m['only_a']} / {m['only_b']}"),
        ("same direction", lambda m: pct(m["direction"])),
        ("same exit reason", lambda m: pct(m["exit_reason"])),
        ("entry diff median / p90 (pts)", lambda m: f"{m['entry_median']:.2f} / {m['entry_p90']:.2f}"),
        ("entry within 1 tick", lambda m: pct(m["entry_within_tick"])),
        ("exit diff median / p90 (pts)", lambda m: f"{m['exit_median']:.2f} / {m['exit_p90']:.2f}"),
        ("exit within 1 tick", lambda m: pct(m["exit_within_tick"])),
        ("net P&L first / second", lambda m: f"${m['pnl_a']:,.0f} / ${m['pnl_b']:,.0f}"),
    ]
    return _table([[label, *(fmt(m) for m in pairs.values())] for label, fmt in rows], ["", *pairs])


def _totals_table(runs: dict[str, pd.DataFrame]) -> str:
    years = sorted({d.year for f in runs.values() for d in f["day"]})
    rows = []
    for year in [*years, None]:
        cells = ["all" if year is None else year]
        for frame in runs.values():
            part = frame if year is None else frame[[d.year == year for d in frame["day"]]]
            t = totals(part)
            cells.append(f"{t['trades']} / ${t['net']:,.0f} / {t['pf']:.3f} / {t['win']:.1%}")
        rows.append(cells)
    return _table(rows, ["year", *(f"{n}: trades / net / PF / win" for n in runs)])


def compare(export: Path, chart_timezone: str, config: OpeningRangeConfig | None = None,
            out_dir: Path | None = None) -> dict:
    config = config or load_opening_range_config()
    tick = load_contracts()[config.symbol].tick_size
    bars = load_in_sample(config.symbol).loc[config.start: config.end]

    exported = read_trades(export, chart_timezone)
    inside = (exported["entry_ts"] < in_sample_cut()) & exported["entry_ts"].between(bars.index[0], bars.index[-1])
    tv = tv_frame(exported[inside])

    rules = limits_off(load_prop_rules())
    runs = {name: run_a1(bars, cfg, rules).trades for name, cfg in (
        ("rules", config), ("aligned", dataclasses.replace(config, **ALIGNED)),
    )}
    frames = {"TradingView": tv, **{name: native_frame(t) for name, t in runs.items()}}

    def outside_roll(f):
        return f[[not in_roll_week(d) for d in f["day"]]]

    def in_roll(f):
        return f[[in_roll_week(d) for d in f["day"]]]

    pairs = {
        "aligned vs TV, outside roll weeks": agreement(
            outside_roll(frames["aligned"]), outside_roll(tv), tick),
        "aligned vs TV, roll weeks": agreement(in_roll(frames["aligned"]), in_roll(tv), tick),
        "aligned vs TV, all": agreement(frames["aligned"], tv, tick),
        "rules vs aligned": agreement(frames["rules"], frames["aligned"], tick),
        "rules vs TV, all": agreement(frames["rules"], tv, tick),
    }
    head = pairs["aligned vs TV, outside roll weeks"]
    ranged = days_with_a_range(bars, config)
    result = {
        "pairs": pairs,
        "totals": {name: totals(f) for name, f in frames.items()},
        "tv_trades_dropped_outside_window": int((~inside).sum()),
        "tv_days_without_our_range": sorted(d for d in set(tv["day"]) - ranged),
        "days_with_range": len(ranged),
        "ambiguous": {name: ambiguous_bars(t, bars) for name, t in runs.items()},
        "expectation_met": bool(head["direction"] >= 0.95 and head["entry_median"] <= tick + 1e-9),
    }

    result["report"] = "\n\n".join([
        "# A1: native engine vs TradingView screen (in-sample)",
        (f"Window {config.start} to {config.end}, {config.symbol}, {config.target_r:g}R, 1m native vs 5m TradingView. "
        f"Days with an opening range in our data: {len(ranged)}. TradingView trade days without one: "
        f"{len(result['tv_days_without_our_range'])}. TradingView trades outside the window (ignored): "
        f"{result['tv_trades_dropped_outside_window']}."),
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
    parser.add_argument("--out", type=Path, default=PROJECT_ROOT / "reports" / "A1")
    args = parser.parse_args(argv)
    print(compare(args.export, args.tz, out_dir=args.out)["report"])
    print(f"written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
