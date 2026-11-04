"""A SYNTHETIC results file for building the Pass Lab dashboard before the grid has run. Every number is a seeded
random draw, in the exact schema `aggregate.py` writes, and the document says `"synthetic": true`.

It is not an estimate of anything. It reads no parity record, signal cache or market data: the only thing it takes
from the experiment is the list of grid dimensions, and `tests/test_pass_lab_fixture.py` watches the files it opens.
The start dates are plain weekdays, not the real calendar.

It never writes the real results path, so the real file cannot be confused with it or blocked by it.

Usage (repo root):  python -m propbt.research.pass_lab.fixture
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from propbt.config import PROJECT_ROOT
from propbt.research.pass_lab.grid import INSTRUMENTS, NULL_SEEDS, RISK_USD, TARGET_R, PassLabConfig, all_configs

FIXTURE_PATH = PROJECT_ROOT / "reports" / "E2" / "synthetic" / "pass_lab.synthetic.json"
SEED = 20261104
N_STARTS = 779
MAX_ACCOUNTS = 10
HORIZON_DAYS = 60
BLOCKS = (60, 20, 120)
CAVEAT = "best of 640 configs, in-sample: optimistic until OOS confirms."
HEADLINE = "Synthetic fixture: random numbers. No experiment has run, and nothing here is evidence."
SESSION_NAMES = ("globex_reopen", "asia", "london", "ny")
FIRST_DAY = dt.date(2021, 7, 19)

ClassKey = Tuple[int, float, int, Optional[float], bool, float, str]


def _weekdays(n: int) -> List[dt.date]:
    days, day = [], FIRST_DAY
    while len(days) < n:
        if day.weekday() < 5:
            days.append(day)
        day += dt.timedelta(days=1)
    return days


def _class_key(symbol: str, config: PassLabConfig) -> ClassKey:
    """The two structural duplicates the prereg names, so the ≡ n collapse has real work to do: with one trade a day
    the profit stop cannot act, and on MNQ $1,000 and $1,500 size identically."""
    risk = 1000 if symbol == "MNQ" and config.risk_usd == 1500 else config.risk_usd
    stop = None if config.max_trades == 1 else config.profit_stop
    return (risk, config.target_r, config.max_trades, stop, config.dll_on, config.consistency, config.session_arm)


def _config_fields(config: PassLabConfig) -> dict:
    return {
        "id": config.id, "risk_usd": config.risk_usd, "target_r": config.target_r, "max_trades": config.max_trades,
        "profit_stop": config.profit_stop, "dll_on": config.dll_on, "consistency": config.consistency,
        "session_arm": config.session_arm,
    }


def _ci(rng: np.random.Generator, centre: float, half: float) -> List[float]:
    skew = float(rng.uniform(-0.2, 0.2))
    return [centre - half * (1 + skew), centre + half * (1 - skew)]


def _fail_split(rng: np.random.Generator, passed: float, dll_on: bool) -> Dict[str, float]:
    shares = rng.dirichlet((6.0, 3.0 if dll_on else 0.001, 1.5)) * (1.0 - passed)
    mll, dll_dead, timeout = float(shares[0]), float(shares[1]) if dll_on else 0.0, float(shares[2])
    if not dll_on:
        mll += float(shares[1])
    return {"passed": passed, "mll": mll, "dll_dead": dll_dead, "timeout": timeout,
            "timeout_target_hit": timeout * float(rng.uniform(0.0, 0.5))}


def _durations(rng: np.random.Generator, n: int) -> Tuple[np.ndarray, np.ndarray]:
    days = np.clip(np.round(rng.gamma(2.0, rng.uniform(3.0, 12.0), n)), 1, HORIZON_DAYS).astype(int)
    trades = np.maximum(1, np.round(days * rng.uniform(0.5, 1.5))).astype(int)
    return days, trades


def _duration_stats(days: np.ndarray, trades: np.ndarray) -> dict:
    if len(days) == 0:
        return {"median_days": None, "p90_days": None, "median_trades": None, "p90_trades": None}
    return {"median_days": float(np.percentile(days, 50)), "p90_days": float(np.percentile(days, 90)),
            "median_trades": float(np.percentile(trades, 50)), "p90_trades": float(np.percentile(trades, 90))}


def _curve(rng: np.random.Generator, rate: float) -> List[float]:
    """A rising P(at least one pass within k), below the independent line because losses cluster in the real thing."""
    survive, out = 1.0, []
    for _ in range(MAX_ACCOUNTS):
        survive *= 1.0 - rate * float(rng.uniform(0.7, 1.0))
        out.append(1.0 - survive)
    return out


def _independent(rate: float) -> List[float]:
    return [1.0 - (1.0 - rate) ** k for k in range(1, MAX_ACCOUNTS + 1)]


def _share(rng: np.random.Generator, arm: str) -> Dict[str, float]:
    if arm == "ny_only":
        return dict(zip(SESSION_NAMES, (0.0, 0.0, 0.0, 1.0)))
    asia = float(rng.uniform(0.6, 0.9))
    london = float(rng.uniform(0.0, 1.0 - asia))
    return dict(zip(SESSION_NAMES, (0.0, asia, london, 1.0 - asia - london)))


def _class_row(rng: np.random.Generator, config: PassLabConfig, starts: List[dt.date], n_attempts_each: int) -> dict:
    """One class of identical configs. Draws are independent of risk, target and every other setting on purpose: the
    file exists to exercise the panel, and a pattern across the grid would read as a finding."""
    null_rates = np.clip(rng.uniform(0.02, 0.38) + rng.normal(0.0, 0.015, len(NULL_SEEDS)), 0.0, 1.0)
    null_rate = float(null_rates.mean())
    never_passes = rng.random() < 0.02             # keeps "undefined, not zero" in view
    n_pass = 0 if never_passes else int(round(np.clip(null_rate + rng.normal(0.0, 0.03), 0.0, 0.9) * N_STARTS))
    rate = n_pass / N_STARTS
    gap = rate - null_rate
    # At least 1.3 x the gap, so the interval always spans zero and no row clears the evidence line by chance:
    # only `_force_one_qualifier` does, which keeps the panel's states deliberate.
    half = max(float(rng.uniform(0.04, 0.12)), abs(gap) * 1.3)
    gap_ci = {f"L{b}": _ci(rng, gap, half * {60: 1.0, 20: 1.0, 120: 1.2}[b]) for b in BLOCKS}

    days, trades = _durations(rng, n_pass)
    n_null = int(round(null_rate * N_STARTS)) * len(NULL_SEEDS)
    null_days, null_trades = _durations(rng, n_null)
    picks = rng.permutation(N_STARTS)
    arm = config.session_arm
    return {
        "pass_rate": rate,
        "pass_rate_ci": _ci(rng, rate, half * 0.8),
        "null_pass_rate": null_rate,
        "null_pass_rate_ci": _ci(rng, null_rate, half * 0.6),
        "null_seed_range": [float(null_rates.min()), float(null_rates.max())],
        "gap": gap,
        "gap_ci": gap_ci,
        "accounts_per_pass": None if rate <= 0 else 1.0 / rate,
        "null_accounts_per_pass": None if null_rate <= 0 else 1.0 / null_rate,
        "to_pass": _duration_stats(days, trades),
        "null_to_pass": _duration_stats(null_days, null_trades),
        "days_to_pass_hist": np.bincount(days, minlength=HORIZON_DAYS + 1)[1:HORIZON_DAYS + 1].tolist(),
        "null_days_to_pass_hist": (np.bincount(null_days, minlength=HORIZON_DAYS + 1)[1:HORIZON_DAYS + 1] / len(NULL_SEEDS)).tolist(),
        "fail_split": _fail_split(rng, rate, config.dll_on),
        "null_fail_split": _fail_split(rng, null_rate, config.dll_on),
        "accounts_curve": _curve(rng, rate),
        "accounts_curve_fixed_set": _curve(rng, rate),
        "accounts_curve_independent": _independent(rate),
        "null_accounts_curve": _curve(rng, null_rate),
        "null_accounts_curve_fixed_set": _curve(rng, null_rate),
        "null_accounts_curve_independent": _independent(null_rate),
        "gap_by_year": {str(y): float(gap + rng.normal(0.0, 0.05)) for y in sorted({d.year for d in starts})},
        "long_fraction": float(rng.uniform(0.4, 0.6)),
        "session_share": _share(rng, arm),
        "null_session_share": _share(rng, arm),
        "cap_bind_rate": float(rng.uniform(0.0, 1.0)) if config.risk_usd >= 1000 else 0.0,
        "floor_overshoot_rate": 0.0,
        "sample_start": {
            "passed": None if n_pass == 0 else starts[int(picks[0])].isoformat(),
            "failed": starts[int(picks[1])].isoformat(),
        },
        "_null_rates": null_rates,
    }


def _force_one_qualifier(row: dict, rng: np.random.Generator) -> None:
    """One instrument gets a config over the evidence line, so the panel's "one instrument only" state is exercised."""
    rate = min(row["null_pass_rate"] + 0.14, 0.95)
    row["pass_rate"] = rate
    row["gap"] = rate - row["null_pass_rate"]
    row["gap_ci"] = {f"L{b}": _ci(rng, row["gap"], 0.05 * {60: 1.0, 20: 0.75, 120: 1.2}[b]) for b in BLOCKS}
    row["accounts_per_pass"] = 1.0 / rate
    row["accounts_curve_independent"] = _independent(rate)
    row["accounts_curve"] = _curve(rng, rate)
    row["accounts_curve_fixed_set"] = _curve(rng, rate)
    row["fail_split"] = _fail_split(rng, rate, row["fail_split"]["dll_dead"] > 0)


def _benchmark(null_rates: np.ndarray) -> np.ndarray:
    n_seeds = null_rates.shape[1]
    others = (null_rates.sum(axis=1, keepdims=True) - null_rates) / (n_seeds - 1)
    return (null_rates - others).max(axis=0)


def _neighbours(by_key: Dict[tuple, dict], config: PassLabConfig) -> List[dict]:
    out = []
    r, t = RISK_USD.index(config.risk_usd), TARGET_R.index(config.target_r)
    pairs = [(RISK_USD[i], config.target_r) for i in (r - 1, r + 1) if 0 <= i < len(RISK_USD)]
    pairs += [(config.risk_usd, TARGET_R[i]) for i in (t - 1, t + 1) if 0 <= i < len(TARGET_R)]
    for risk, target in pairs:
        row = by_key[(risk, target, config.max_trades, config.profit_stop, config.dll_on, config.consistency, config.session_arm)]
        out.append({"risk_usd": risk, "target_r": target, "gap": row["gap"]})
    return out


def _instrument(symbol: str, rng: np.random.Generator, starts: List[dt.date], force_qualifier: bool) -> dict:
    configs = all_configs()
    classes: Dict[ClassKey, dict] = {}
    first_of_class: Dict[ClassKey, int] = {}
    sizes: Dict[ClassKey, int] = {}
    for i, config in enumerate(configs):
        key = _class_key(symbol, config)
        if key not in classes:
            classes[key] = _class_row(rng, config, starts, N_STARTS)
            first_of_class[key] = i
        sizes[key] = sizes.get(key, 0) + 1
    if force_qualifier:
        _force_one_qualifier(max(classes.values(), key=lambda r: r["gap"]), rng)

    distinct = sorted(first_of_class.values())
    benchmark = _benchmark(np.array([classes[_class_key(symbol, configs[i])]["_null_rates"] for i in distinct]))
    rows: List[dict] = []
    for config in configs:
        key = _class_key(symbol, config)
        row = {k: v for k, v in classes[key].items() if k != "_null_rates"}
        row.update(_config_fields(config))
        first = configs[first_of_class[key]]
        row["duplicate_of"] = None if first.id == config.id else first.id
        row["duplicates"] = sizes[key]
        row["evidence"] = bool(row["gap_ci"]["L60"][0] > 0 and row["gap"] > float(benchmark.max()))
        rows.append(row)

    by_key = {(c.risk_usd, c.target_r, c.max_trades, c.profit_stop, c.dll_on, c.consistency, c.session_arm): r
              for c, r in zip(configs, rows)}
    ranked = sorted(distinct, key=lambda i: (-rows[i]["gap"], -rows[i]["gap_ci"]["L60"][0], i))
    first_signal = [r for r in rows if r["session_arm"] == "first_signal"]
    return {
        "symbol": symbol,
        "n_nominal": len(configs),
        "n_distinct": len(distinct),
        "benchmark": benchmark.tolist(),
        "largest_gap": rows[ranked[0]]["gap"],
        "largest_gap_id": rows[ranked[0]]["id"],
        "evidence_ids": [rows[i]["id"] for i in distinct if rows[i]["evidence"]],
        "top10": [{"id": rows[i]["id"], "neighbours": _neighbours(by_key, configs[i])} for i in ranked[:10]],
        "touches": {name: int(rng.integers(0, 50_000)) for name in ("stale_eod", "phantom_crossed", "phantom_trade")}
        | {"attempts": len(configs) * (len(NULL_SEEDS) + 1) * N_STARTS},
        "first_signal_session_share": {name: float(np.mean([r["session_share"][name] for r in first_signal])) for name in SESSION_NAMES},
        "floor_overshoot_max": 0.0,
        "configs": rows,
        "start_dates": [d.isoformat() for d in starts],
        "_distinct": distinct,
    }


def build_fixture(seed: int = SEED) -> dict:
    rng = np.random.default_rng(seed)
    starts = _weekdays(N_STARTS)
    instruments = {symbol: _instrument(symbol, rng, starts, force_qualifier=symbol == "MES") for symbol in INSTRUMENTS}

    per_seed, candidates = [], []
    for symbol, data in instruments.items():
        rows = data["configs"]
        distinct = data.pop("_distinct")
        per_seed.append(np.array(data["benchmark"]))
        candidates += [(symbol, rows[i]) for i in distinct]
    ranked = sorted(candidates, key=lambda c: (-c[1]["gap"], -c[1]["gap_ci"]["L60"][0]))
    return {
        "synthetic": True,
        "meta": {
            "created_utc": "2026-11-04T00:00:00+00:00",     # fixed, so the same seed gives the same file
            "git_commit": "synthetic",
            "engine_convention": 3,
            "rules_version": 3,
            "inputs_sha256": "synthetic",
            "in_sample_only": True,
            "bootstrap": {"primary_block": 60, "sensitivity_blocks": [20, 120], "resamples": 2000, "seed": 2},
            "null_seeds": len(NULL_SEEDS),
            "max_accounts": MAX_ACCOUNTS,
        },
        "caveat": CAVEAT,
        "headline": HEADLINE,
        "pooled": {
            "benchmark": np.max(np.vstack(per_seed), axis=0).tolist(),
            "largest_gap": ranked[0][1]["gap"],
            "top3": [{"symbol": s, "id": r["id"], "gap": r["gap"], "gap_ci": r["gap_ci"]["L60"]} for s, r in ranked[:3]],
        },
        "instruments": instruments,
    }


def write_fixture(path: Path = FIXTURE_PATH, seed: int = SEED) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(build_fixture(seed), allow_nan=False), encoding="utf-8")
    tmp.replace(path)
    return path


if __name__ == "__main__":
    print("written", write_fixture(), flush=True)
