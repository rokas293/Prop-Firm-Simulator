"""A deterministic, seeded SYNTHETIC futures market in the exact schema of the licensed 1-minute files.

Why it exists: the real bars are licensed and git-ignored, so CI has none, and the strongest checks
(no-look-ahead truncation/scramble, Autopilot-vs-offline parity, stepper streaming equivalence, bot+human
coupling, the daily lock) were deselected there. This module writes a few weeks of MNQ/MES/ZN bars
(and a news calendar) that those checks can run on. It is NOT a model of any real price path and nothing
fitted on it means anything about markets; it only has to be (a) schema-identical, (b) structurally
realistic where the rules look, and (c) byte-for-byte reproducible from the seed.

Schema (propbt/data/loader.py): tz-aware UTC `ts_event` DatetimeIndex, float64 open/high/low/close,
uint64 volume, one `<SYMBOL>_1m.parquet` per symbol next to a `news_events.csv`.

Structure it reproduces (all of it measured on the real files, or required by a rule):
  - CME Globex hours: a trading day is [18:00 ET the evening before, 17:00 ET), the 17:00-18:00 ET
    maintenance halt, Friday 17:00 to Sunday 18:00 weekends. Built from ET wall-clock times through
    zoneinfo, so a DST change moves the UTC bars and nothing else (never a fixed offset).
  - A closed day (a holiday) and a data outage (a gap in a session): bars simply absent.
  - Missing minutes, as in the real files (empty minutes are not written): ~0.5% for MNQ/MES, most
    overnight minutes for ZN.
  - Volatility and volume that vary by ET hour (RTH ~3-6x overnight volatility, ~20x the volume), a
    per-day regime (quiet ... shock), spikes at the 20:00 / 03:00 / 09:30 ET session opens.
  - What the strategy and the prop rules need to fire: every session has a compression with a volume
    dry-up followed by a break (the mean-reversion leg), news shocks at the calendar's events (the news
    legs), a trend day, a V-reversal and a weekend gap per block (daily loss limit, max loss limit,
    consistency), and a 16:10 ET flat-by that actually has positions to flatten.

Reproducibility: every random draw is an INTEGER draw from numpy's PCG64 (`Generator.integers`), and every
derived number uses only `+ - * /`, floor and integer arithmetic (IEEE-exact, no exp/log/normal, so no libm
difference between Windows and Linux). Prices are integer ticks times the tick size, which every float
represents exactly. Same seed -> identical frames (`frame_digest`) on any platform with the same numpy.

    python -m propbt.data.synthetic --out DIR [--seed N]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

GENERATOR_VERSION = 1
DEFAULT_SEED = 20230307
# Written last into every directory this module fills. The backend reads its mere presence (and nothing else) to
# tell synthetic data from licensed data, so a deployment flag can never mislabel which one is mounted.
SYNTHETIC_MARKER = ".synthetic_market.json"
NY = ZoneInfo("America/New_York")

MINUTES_PER_SESSION = 23 * 60            # 18:00 ET -> 17:00 ET
OPEN_MIN = 18 * 60                       # the 18:00 ET reopen, as minute of the ET day
SYMBOLS = ("MNQ", "MES", "ZN")
_SYMBOL_STREAM = {"MNQ": 2, "MES": 3, "ZN": 4}
_COMMON_STREAM, _CALENDAR_STREAM = 1, 0

# ---- the intraday shape, measured on the real MNQ files (2023-03, per ET hour) -------------------------------
# mean 1-minute high-low range in points at ~12,300 and median volume. 17:xx is the halt (no bars).
_HOUR_RANGE_PTS = {
    0: 2.52, 1: 3.01, 2: 4.29, 3: 5.75, 4: 6.56, 5: 6.18, 6: 6.13, 7: 6.36, 8: 11.2, 9: 14.32, 10: 17.08,
    11: 12.16, 12: 11.15, 13: 11.05, 14: 11.45, 15: 12.41, 16: 4.1, 17: 4.1, 18: 6.07, 19: 4.35, 20: 4.34,
    21: 4.37, 22: 3.69, 23: 2.89,
}
_HOUR_VOLUME = {
    0: 53, 1: 65, 2: 105, 3: 166, 4: 196, 5: 149, 6: 172, 7: 191, 8: 407, 9: 908, 10: 1890, 11: 1377,
    12: 1054, 13: 1038, 14: 947, 15: 973, 16: 94, 17: 94, 18: 60, 19: 94, 20: 110, 21: 95, 22: 78, 23: 58,
}
_RANGE_TO_SIGMA = 1.0 / 1.7             # a bar's range is ~1.7 x the sd of its close-to-close step
_REF_MNQ = 12300.0


@dataclass(frozen=True)
class SymbolSpec:
    tick: float
    vol_scale: float          # step volatility in bp relative to MNQ's measured profile
    beta: float               # loading on the shared market factor (the rest is idiosyncratic)
    present_rth: float        # P(a bar is written) per minute, RTH 09:30-16:00 ET
    present_eth: float        # ... and outside it
    volume_scale: float


SYMBOL_SPECS = {
    "MNQ": SymbolSpec(tick=0.25, vol_scale=1.00, beta=0.90, present_rth=0.999, present_eth=0.995, volume_scale=1.0),
    "MES": SymbolSpec(tick=0.25, vol_scale=0.80, beta=0.90, present_rth=0.999, present_eth=0.995, volume_scale=0.9),
    "ZN": SymbolSpec(tick=1 / 64, vol_scale=0.22, beta=0.0, present_rth=0.35, present_eth=0.02, volume_scale=0.02),
}


@dataclass(frozen=True)
class Block:
    """One contiguous stretch of trading days. Each block is an independent price path."""
    first_day: dt.date                       # first trading day (a weekday); its session opens the evening before
    last_day: dt.date
    ref_prices: tuple[tuple[str, float], ...]
    outages: tuple[tuple[str, str], ...] = ()          # (ET "YYYY-MM-DD HH:MM", ET "YYYY-MM-DD HH:MM"), end exclusive
    closed_days: tuple[dt.date, ...] = ()              # trading days with no session at all (a holiday)

    def ref(self, symbol: str) -> float:
        return dict(self.ref_prices)[symbol]


# The defaults sit where the real tests' hardcoded dates sit: 2023-03 (MNQ/MES: causality, decisions,
# parity, coupling, the daily lock; US DST 2023-03-12), 2024-02 (MES stepper/overlay, the Autopilot pass),
# 2025-03 (backend sessions/bars/indicators; US DST 2025-03-09). Outages stay clear of those windows.
DEFAULT_BLOCKS = (
    Block(dt.date(2023, 2, 27), dt.date(2023, 3, 24),
          (("MNQ", 12300.0), ("MES", 3950.0), ("ZN", 115.0)),
          outages=(("2023-03-22 03:10", "2023-03-22 04:35"),)),
    Block(dt.date(2024, 1, 29), dt.date(2024, 2, 23),
          (("MNQ", 17800.0), ("MES", 4950.0), ("ZN", 108.5)),
          outages=(("2024-02-21 10:20", "2024-02-21 11:25"),),
          closed_days=(dt.date(2024, 2, 19),)),            # Presidents' Day
    Block(dt.date(2025, 3, 3), dt.date(2025, 3, 21),
          (("MNQ", 20000.0), ("MES", 5800.0), ("ZN", 108.0)),
          outages=(("2025-03-18 12:10", "2025-03-18 13:40"),)),
)


@dataclass(frozen=True)
class SyntheticSpec:
    seed: int = DEFAULT_SEED
    blocks: tuple[Block, ...] = DEFAULT_BLOCKS
    symbols: tuple[str, ...] = SYMBOLS


def default_spec(seed: int = DEFAULT_SEED) -> SyntheticSpec:
    return SyntheticSpec(seed=seed)


# ---- calendar -------------------------------------------------------------------------------------------------

def trading_days(block: Block) -> list[dt.date]:
    out, d = [], block.first_day
    while d <= block.last_day:
        if d.weekday() < 5 and d not in block.closed_days:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def _session_open(day: dt.date) -> pd.Timestamp:
    """18:00 ET of the calendar day before `day`'s trading day (Monday's session opens on Sunday evening;
    the session after a closed day opens the evening before, too)."""
    evening = day - dt.timedelta(days=1)
    return pd.Timestamp(year=evening.year, month=evening.month, day=evening.day, hour=18, tz=NY)


def _day_close(day: dt.date) -> pd.Timestamp:
    return pd.Timestamp(year=day.year, month=day.month, day=day.day, hour=17, tz=NY)


@dataclass
class _Grid:
    """Every trading minute of one block: the UTC instants and what they mean on the ET wall clock."""
    ts_ns: np.ndarray                 # int64 UTC nanoseconds
    day_pos: np.ndarray               # index of the trading day (into `days`)
    since_open: np.ndarray            # minutes since that day's 18:00 ET reopen
    et_hour: np.ndarray
    et_min_of_day: np.ndarray
    days: list[dt.date]
    day_start: np.ndarray             # first row of each day
    day_len: np.ndarray


def _build_grid(block: Block) -> _Grid:
    days = trading_days(block)
    parts, day_pos, starts, lens = [], [], [], []
    row = 0
    for i, day in enumerate(days):
        start = _session_open(day).tz_convert("UTC")
        end = _day_close(day).tz_convert("UTC")
        n = int((end - start) / pd.Timedelta(minutes=1))
        parts.append(start.value + np.arange(n, dtype=np.int64) * 60_000_000_000)
        day_pos.append(np.full(n, i, dtype=np.int64))
        starts.append(row)
        lens.append(n)
        row += n
    ts_ns = np.concatenate(parts)
    ny = pd.DatetimeIndex(ts_ns, tz="UTC").tz_convert(NY)
    et_min = (ny.hour * 60 + ny.minute).to_numpy().astype(np.int64)
    return _Grid(
        ts_ns=ts_ns, day_pos=np.concatenate(day_pos), since_open=(et_min - OPEN_MIN) % 1440,
        et_hour=(et_min // 60), et_min_of_day=et_min, days=days,
        day_start=np.array(starts, dtype=np.int64), day_len=np.array(lens, dtype=np.int64),
    )


def _et_to_pos(grid: _Grid, day_i: int, hh: int, mm: int) -> int:
    """Row of ET `hh:mm` inside trading day `day_i` (clipped to the day)."""
    off = (hh * 60 + mm - OPEN_MIN) % 1440
    return int(grid.day_start[day_i] + min(off, int(grid.day_len[day_i]) - 1))


# ---- randomness: integer draws only ---------------------------------------------------------------------------

def _rng(seed: int, stream: int, block_i: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence([seed, stream, block_i])))


_UNIT_SD = 591.2          # sd of the sum of four uniform integers in [0, 1023]
_UNIT_MEAN = 2046.0


def _unit_noise(rng: np.random.Generator, n: int) -> np.ndarray:
    """~N(0,1)-shaped, bounded, from integer draws only; with a rare fat tail (x3 / x2)."""
    s = rng.integers(0, 1024, size=(4, n), dtype=np.int64).sum(axis=0)
    e = (s.astype(np.float64) - _UNIT_MEAN) / _UNIT_SD
    t = rng.integers(0, 4096, size=n, dtype=np.int64)
    scale = 1.0 + (t < 64).astype(np.float64) + 2.0 * (t < 4).astype(np.float64)
    return e * scale


def _uniform(rng: np.random.Generator, n: int) -> np.ndarray:
    return rng.integers(0, 1 << 20, size=n, dtype=np.int64).astype(np.float64) / float(1 << 20)


# ---- news calendar --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class NewsEvent:
    day: dt.date                # the ET calendar day
    hh: int
    mm: int
    name: str
    impact: str

    def utc(self) -> pd.Timestamp:
        return pd.Timestamp(year=self.day.year, month=self.day.month, day=self.day.day,
                            hour=self.hh, minute=self.mm, tz=NY).tz_convert("UTC")


def block_news(block: Block) -> list[NewsEvent]:
    """High-impact events on Wednesdays 08:30 ET and the first Friday 08:30 ET, one 14:00 ET statement in the
    second week, medium-impact ones on Tuesdays 10:00 ET. Calendar-driven, no randomness."""
    events, wed_seen, fri_seen = [], 0, 0
    for day in trading_days(block):
        wd = day.weekday()
        if wd == 2:
            wed_seen += 1
            events.append(NewsEvent(day, 8, 30, "CPI", "high"))
            if wed_seen == 2:
                events.append(NewsEvent(day, 14, 0, "FOMC Statement", "high"))
        elif wd == 4 and fri_seen == 0:
            fri_seen += 1
            events.append(NewsEvent(day, 8, 30, "Nonfarm Payrolls", "high"))
        elif wd == 1:
            events.append(NewsEvent(day, 10, 0, "ISM Services", "medium"))
    return events


def news_events(spec: SyntheticSpec | None = None) -> pd.DataFrame:
    """The synthetic calendar in news_events.csv's format (timestamp_utc, event, impact), sorted."""
    spec = spec or default_spec()
    rows = [(e.utc(), e.name, e.impact) for b in spec.blocks for e in block_news(b)]
    rows.sort(key=lambda r: r[0])
    return pd.DataFrame({
        "timestamp_utc": [r[0].strftime("%Y-%m-%dT%H:%M:%SZ") for r in rows],
        "event": [r[1] for r in rows],
        "impact": [r[2] for r in rows],
    })


# ---- the per-minute shape of one block ------------------------------------------------------------------------

_DAY_REGIMES = (0.65, 0.8, 1.0, 1.0, 1.15, 1.4)     # sd multiplier; an extra "shock" day is added by the calendar
_SESSION_WINDOWS = (("asia", 20 * 60, 7 * 60), ("london", 3 * 60, 6 * 60 + 30), ("ny", 9 * 60 + 30, 7 * 60))   # (name, ET minute, minutes to 17:00-ish)


@dataclass
class _Shape:
    sigma_bp: np.ndarray      # step sd in bp per minute (before the symbol scale)
    volume_mult: np.ndarray
    drift_bp: np.ndarray
    gap_bp: np.ndarray        # added once, on the first bar of a day
    spikes: list[tuple[int, int, int]] = field(default_factory=list)   # (row of the anchor bar, observation bars, direction)


def _block_shape(block: Block, grid: _Grid, seed: int, block_i: int) -> _Shape:
    cal = _rng(seed, _CALENDAR_STREAM, block_i)
    n, n_days = len(grid.ts_ns), len(grid.days)

    prof = np.array([_HOUR_RANGE_PTS[h] for h in range(24)], dtype=np.float64)
    sigma_h = prof * (1.0 / _REF_MNQ) * 1e4 * _RANGE_TO_SIGMA
    vol_h = np.array([_HOUR_VOLUME[h] for h in range(24)], dtype=np.float64)
    sigma = sigma_h[grid.et_hour].copy()
    volume = vol_h[grid.et_hour].copy()

    # per-day regime, and which days carry the one-off structures
    regime = np.array([_DAY_REGIMES[int(cal.integers(0, len(_DAY_REGIMES)))] for _ in range(n_days)])
    order = [int(i) for i in cal.permutation(n_days)]
    # a shock day, a trend day and a V-reversal (RTH days), away from the first and last day of the block
    interior = [i for i in order if 1 <= i < n_days - 1]
    shock_i, trend_i, vrev_i = interior[0], interior[1], interior[2]
    regime[shock_i] = 2.2
    mondays = [i for i, d in enumerate(grid.days) if d.weekday() == 0 and i > 0]
    gap_i = mondays[int(cal.integers(0, len(mondays)))] if mondays else interior[3]

    drift = np.zeros(n)
    gap = np.zeros(n)
    spikes: list[tuple[int, int, int]] = []
    sigma *= regime[grid.day_pos]

    rth_lo, rth_hi = 9 * 60 + 30, 16 * 60
    in_rth = (grid.et_min_of_day >= rth_lo) & (grid.et_min_of_day < rth_hi)
    # +-1.8% over the RTH session on the trend day (0.06 x the peak step sd per minute), up then 2x down on the V day
    sign = 1.0 if int(cal.integers(0, 2)) else -1.0
    t_mask = in_rth & (grid.day_pos == trend_i)
    drift[t_mask] = sign * 0.47
    v_first = in_rth & (grid.day_pos == vrev_i) & (grid.et_min_of_day < 12 * 60 + 45)
    v_second = in_rth & (grid.day_pos == vrev_i) & (grid.et_min_of_day >= 12 * 60 + 45)
    drift[v_first] = -sign * 0.55
    drift[v_second] = sign * 0.55
    gdir = 1.0 if int(cal.integers(0, 2)) else -1.0
    gap[grid.day_start[gap_i]] = gdir * 70.0       # a weekend gap of 0.7%

    # compression -> dry-up -> break, in every session of every day
    for d in range(n_days):
        base, length = int(grid.day_start[d]), int(grid.day_len[d])
        for _name, anchor_min, _span in _SESSION_WINDOWS:
            a = (anchor_min - OPEN_MIN) % 1440
            end = {20 * 60: (3 * 60 - OPEN_MIN) % 1440, 3 * 60: (9 * 60 + 30 - OPEN_MIN) % 1440,
                   9 * 60 + 30: length}[anchor_min]
            room = end - a - 120
            if room < 10:
                continue
            start = a + 45 + int(cal.integers(0, max(1, room - 45)))
            # quiet minutes: the Asia night is the quietest and longest (a market that stays consolidated is how a
            # session reaches the mean-reversion leg's per-session cap), RTH the shortest
            clen = {20 * 60: 60 + int(cal.integers(0, 100)), 3 * 60: 35 + int(cal.integers(0, 45)),
                    9 * 60 + 30: 28 + int(cal.integers(0, 22))}[anchor_min]
            blen = 8 + int(cal.integers(0, 8))                # then a burst
            lo, hi = base + start, base + min(start + clen, length - 1)
            sigma[lo:hi] *= 0.26 if anchor_min == 9 * 60 + 30 else 0.5
            volume[lo:hi] *= 0.3
            bd = 1.0 if int(cal.integers(0, 2)) else -1.0
            b_lo, b_hi = hi, min(hi + blen, base + length - 1)
            sigma[b_lo:b_hi] *= 1.9
            volume[b_lo:b_hi] *= 1.6
            drift[b_lo:b_hi] += bd * 0.5

    # the session-open spikes (20:00, 03:00, 09:30 ET): wide, directional, decaying over a few minutes
    for d in range(n_days):
        for _name, anchor_min, _span in _SESSION_WINDOWS:
            p = _et_to_pos(grid, d, anchor_min // 60, anchor_min % 60)
            od = 1.0 if int(cal.integers(0, 2)) else -1.0
            spikes.append((p, 3, int(od)))
            for k, (m, dm) in enumerate(((3.2, 1.3), (2.6, 1.0), (2.0, 0.8), (1.6, 0.0), (1.3, 0.0))):
                if p + k < n:
                    sigma[p + k] *= m
                    volume[p + k] *= m
                    drift[p + k] += od * dm

    # news shocks
    for ev in block_news(block):
        if ev.impact != "high":
            continue
        if ev.day not in grid.days:
            continue
        d = grid.days.index(ev.day)
        p = _et_to_pos(grid, d, ev.hh, ev.mm)
        nd = 1.0 if int(cal.integers(0, 2)) else -1.0
        spikes.append((p, 5, int(nd)))
        for k, (m, dm) in enumerate(((5.0, 1.6), (3.5, 1.2), (2.5, 0.8), (2.0, 0.4), (2.0, 0.0),
                                     (1.7, 0.0), (1.5, 0.0), (1.4, 0.0), (1.3, 0.0), (1.2, 0.0))):
            if p + k < n:
                sigma[p + k] = max(sigma[p + k], sigma_h[grid.et_hour[p + k]] * regime[d] * m)
                volume[p + k] *= m
                drift[p + k] += nd * dm
    return _Shape(sigma_bp=sigma, volume_mult=volume, drift_bp=drift, gap_bp=gap, spikes=spikes)


# ---- one symbol's bars ----------------------------------------------------------------------------------------

def _presence(grid: _Grid, sym: SymbolSpec, rng: np.random.Generator, block: Block) -> np.ndarray:
    n = len(grid.ts_ns)
    rth = (grid.et_min_of_day >= 9 * 60 + 30) & (grid.et_min_of_day < 16 * 60)
    p = np.where(rth, sym.present_rth, sym.present_eth)
    keep = (rng.integers(0, 1 << 20, size=n, dtype=np.int64).astype(np.float64) / float(1 << 20)) < p
    # bars the rules read must exist: the reopen, the session anchors (+ the observation window), the RTH
    # open, the 16:10 flat-by, and the minute of every news event
    m = grid.et_min_of_day
    must = ((m >= 18 * 60) & (m < 18 * 60 + 6)) | ((m >= 19 * 60 + 55) & (m < 20 * 60 + 8)) | \
           ((m >= 2 * 60 + 55) & (m < 3 * 60 + 8)) | ((m >= 9 * 60 + 25) & (m < 9 * 60 + 40)) | \
           ((m >= 16 * 60 + 5) & (m < 16 * 60 + 15))
    keep |= must
    for ev in block_news(block):
        if ev.day in grid.days:
            p0 = _et_to_pos(grid, grid.days.index(ev.day), ev.hh, ev.mm)
            keep[max(0, p0 - 6):p0 + 16] = True
    for start, end in block.outages:
        s = pd.Timestamp(start, tz=NY).tz_convert("UTC").value
        e = pd.Timestamp(end, tz=NY).tz_convert("UTC").value
        keep &= ~((grid.ts_ns >= s) & (grid.ts_ns < e))
    return keep


def _block_frame(block: Block, block_i: int, spec: SyntheticSpec, common: np.ndarray, grid: _Grid, shape: _Shape,
                 symbol: str) -> pd.DataFrame:
    sym = SYMBOL_SPECS[symbol]
    n = len(grid.ts_ns)
    rng = _rng(spec.seed, _SYMBOL_STREAM[symbol], block_i)
    ref = block.ref(symbol)
    k = ref / (1e4 * sym.tick)                                  # ticks per bp
    idio = _unit_noise(rng, n)
    mix = sym.beta * common + (1.0 - sym.beta * sym.beta) ** 0.5 * idio if sym.beta else idio

    sigma_bp = shape.sigma_bp * sym.vol_scale
    step = np.floor(mix * sigma_bp * k + shape.drift_bp * sym.vol_scale * k * 0.12 + shape.gap_bp * k + 0.5).astype(np.int64)
    # a session open / news event needs a CLEAR spike: the strategy skips a tie between the observation window's
    # close and the bar before the anchor, so a zero net move over the window is nudged one tick the spike's way
    for p, obs, direction in shape.spikes:
        if p + obs <= n and p > 0 and int(step[p:p + obs].sum()) == 0:
            step[p + obs - 1] += direction
    sigma_ticks = sigma_bp * k
    start_tick = round(ref / sym.tick)
    close_t = start_tick + np.cumsum(step)
    prev_close = np.concatenate(([start_tick], close_t[:-1]))
    jitter = np.floor(_unit_noise(rng, n) * sigma_ticks * 0.22 + 0.5).astype(np.int64)
    open_t = prev_close + jitter
    open_t[0] = start_tick
    wick_hi = np.floor(np.abs(_unit_noise(rng, n)) * sigma_ticks * 0.55).astype(np.int64)
    wick_lo = np.floor(np.abs(_unit_noise(rng, n)) * sigma_ticks * 0.55).astype(np.int64)
    high_t = np.maximum(open_t, close_t) + wick_hi
    low_t = np.minimum(open_t, close_t) - wick_lo
    low_t = np.maximum(low_t, 1)

    move = np.abs(close_t - prev_close).astype(np.float64) / np.maximum(sigma_ticks, 1e-9)
    v = shape.volume_mult * sym.volume_scale * (0.45 + _uniform(rng, n) * 0.7 + np.minimum(move, 4.0) * 0.18)
    volume = np.maximum(np.floor(v), 1.0).astype(np.uint64)

    keep = _presence(grid, sym, rng, block)
    idx = pd.DatetimeIndex(grid.ts_ns[keep], tz="UTC", name="ts_event")
    tick = sym.tick
    return pd.DataFrame(
        {
            "open": open_t[keep].astype(np.float64) * tick,
            "high": high_t[keep].astype(np.float64) * tick,
            "low": low_t[keep].astype(np.float64) * tick,
            "close": close_t[keep].astype(np.float64) * tick,
            "volume": volume[keep],
        },
        index=idx,
    )


def generate(spec: SyntheticSpec | None = None) -> dict[str, pd.DataFrame]:
    """One DataFrame per symbol, in the loader's schema. Pure function of `spec`."""
    spec = spec or default_spec()
    frames: dict[str, list[pd.DataFrame]] = {s: [] for s in spec.symbols}
    for bi, block in enumerate(spec.blocks):
        grid = _build_grid(block)
        shape = _block_shape(block, grid, spec.seed, bi)
        common = _unit_noise(_rng(spec.seed, _COMMON_STREAM + 100, bi), len(grid.ts_ns))
        for symbol in spec.symbols:
            frames[symbol].append(_block_frame(block, bi, spec, common, grid, shape, symbol))
    return {s: pd.concat(parts) for s, parts in frames.items()}


# ---- fingerprints and files -----------------------------------------------------------------------------------

def frame_digest(df: pd.DataFrame) -> str:
    """sha256 over the index and every column's raw bytes: equal iff the frames are bit-identical."""
    h = hashlib.sha256()
    h.update(str(df.index.tz).encode())
    h.update(df.index.asi8.astype("<i8").tobytes())
    for col in ("open", "high", "low", "close"):
        h.update(df[col].to_numpy(dtype="<f8").tobytes())
    h.update(df["volume"].to_numpy(dtype="<u8").tobytes())
    return h.hexdigest()


def spec_fingerprint(spec: SyntheticSpec | None = None) -> dict[str, str]:
    return {s: frame_digest(df) for s, df in generate(spec).items()}


@dataclass(frozen=True)
class WrittenData:
    directory: Path
    paths: dict[str, Path] = field(default_factory=dict)
    news_path: Path | None = None


def write_data_dir(directory: Path | str, spec: SyntheticSpec | None = None) -> WrittenData:
    """Write `<SYMBOL>_1m.parquet` (the names data.yaml expects) and `news_events.csv` into `directory`."""
    spec = spec or default_spec()
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    for symbol, df in generate(spec).items():
        paths[symbol] = out / f"{symbol}_1m.parquet"
        df.to_parquet(paths[symbol])
    news_path = out / "news_events.csv"
    news_events(spec).to_csv(news_path, index=False, lineterminator="\n")
    # No timestamp, no path: the directory stays a pure function of the spec. Last, so a half-written dir is unmarked.
    marker = {"generator_version": GENERATOR_VERSION, "seed": spec.seed, "symbols": list(spec.symbols)}
    (out / SYNTHETIC_MARKER).write_bytes((json.dumps(marker, indent=2) + "\n").encode("utf-8"))   # LF on every OS
    return WrittenData(out, paths, news_path)


def is_synthetic_dir(directory: Path | str) -> bool:
    """True iff `directory` holds the marker `write_data_dir` leaves. Existence check only; never raises."""
    try:
        return (Path(directory) / SYNTHETIC_MARKER).is_file()
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Write a deterministic synthetic market (1-minute parquets + news CSV).")
    p.add_argument("--out", type=Path, required=True, help="directory to write (use as PROPBT_DATA_DIR)")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = p.parse_args(argv)
    written = write_data_dir(args.out, default_spec(args.seed))
    for symbol, path in written.paths.items():
        print(f"{symbol}: {path}")
    print(f"news: {written.news_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
