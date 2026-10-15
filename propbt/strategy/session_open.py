"""Session-open strategy legs (CLAUDE.md section 4):

- SessionOpenContinuation (leg 2): at each configured session open
  (Asia/London/NY), take exactly ONE continuation trade in the direction of
  the opening spike.
- MeanReversionLeg (leg 3): after the opening impulse, once the market
  consolidates, fade (or join) a break of structure back toward fair value.
  Up to N trades per session.

News (leg 4) is a separate, later phase. SessionOpenStrategy combines
whichever of the two legs above are enabled into one Strategy.

Design choices not pinned down explicitly by CLAUDE.md, documented here so
they're easy to revisit:
- Entries are MARKET orders for both legs (a continuation/momentum trade
  wants to be in promptly once direction is confirmed; a mean-reversion
  fade wants to be in promptly once the break is confirmed too, not wait
  for a pullback that may not come).
- All lookback windows (observation window, consolidation lookback, swing
  lookback) are wall-clock/bar-count as documented per-parameter below.
  Consolidation/swing detection is scoped to bars from the session's own
  anchor onward -- this leg is about *intraday* structure following that
  session's open, not multi-day swings.
- A tie (close exactly equal to the reference price) is treated as "no
  clear spike" and skipped, not an arbitrary coin flip.
- "fade the break" vs "join then fade" (CLAUDE.md's own phrasing) is
  operationalized as two STATIC per-run modes -- `fade_break` (counter to
  the break, the literal "fade") and `join_break` (with the break, the
  comparable momentum hypothesis) -- selected once per config/run and
  applied consistently, since CLAUDE.md frames this as "a tested config
  switch" (A/B compared across backtest runs), not a two-phase maneuver
  within a single trade.
- A given confirmed swing level is only ever traded once (whether or not
  consolidation gated it), so a market that grinds past the same broken
  level for many bars doesn't spam trades -- a NEW confirmed swing level
  has to form and break for another attempt.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Dict, List, Literal, Optional, Set, Tuple

import numpy as np
import pandas as pd
import yaml

from propbt.config import SessionsConfig
from propbt.data.sessions import fair_value, session_anchor_utc
from propbt.engine.decisions import DecisionLog, fmt_points, fmt_price, inp, level, session_name
from propbt.engine.events import Order, OrderType, Side
from propbt.strategy.base import BarState

ALLOWED_RR = (1.0, 1.5, 2.0)

# The compact on-chart wording of each skip reason (decision records, propbt/engine/decisions.py).
SKIP_SHORT = {
    "no_fair_value": "no fair value",
    "no_clear_spike": "no clear spike",
    "no_consolidation": "no consolidation",
    "session_cap": "session cap",
}


def _bars_from(history: pd.DataFrame, ts: pd.Timestamp) -> pd.DataFrame:
    """bars with index >= ts, via binary search -- O(log n), not a full
    O(n) boolean scan (history can be the whole multi-year backtest)."""
    pos = history.index.searchsorted(ts, side="left")
    return history.iloc[pos:]


# ============================== Leg 2: continuation =========================

DirectionMethod = Literal["close_vs_fair_value", "window_displacement"]


@dataclass(frozen=True)
class ContinuationConfig:
    sessions: Tuple[str, ...]
    direction_method: DirectionMethod
    observation_window_minutes: int
    contracts: int
    sl_points: float
    rr: float

    def __post_init__(self) -> None:
        if self.rr not in ALLOWED_RR:
            raise ValueError(f"rr must be one of {ALLOWED_RR}, got {self.rr}")
        if self.observation_window_minutes < 1:
            raise ValueError("observation_window_minutes must be >= 1")
        if self.sl_points <= 0:
            raise ValueError("sl_points must be positive")
        if self.contracts <= 0:
            raise ValueError("contracts must be positive")
        if self.direction_method not in ("close_vs_fair_value", "window_displacement"):
            raise ValueError(f"Unknown direction_method {self.direction_method!r}")

    @property
    def tp_points(self) -> float:
        return self.sl_points * self.rr


class SessionOpenContinuation:
    """Strategy: on_bar(state) -> orders (propbt/strategy/base.py)."""

    def __init__(
        self, config: ContinuationConfig, sessions_config: SessionsConfig,
        recorder: Optional[DecisionLog] = None,
    ):
        self.config = config
        self.sessions_config = sessions_config
        # A decision recorder (propbt/engine/decisions.py): write-only. With None the leg
        # runs exactly the code it always did; with one it also writes what it saw.
        self.recorder = recorder
        self._handled: Set[Tuple[dt.date, str]] = set()

    def on_bar(self, state: BarState) -> List[Order]:
        session = state.bar.session
        if session is None or session not in self.config.sessions:
            return []

        key = (state.trading_day, session)
        if key in self._handled:
            return []

        anchor_ts = session_anchor_utc(state.trading_day, session, self.sessions_config)
        if state.bar.ts < anchor_ts:
            return []  # defensive; tag_sessions windows shouldn't allow this

        window_end = anchor_ts + pd.Timedelta(minutes=self.config.observation_window_minutes - 1)
        if state.bar.ts < window_end:
            return []  # observation window hasn't fully elapsed yet

        # exactly one attempt per session-open, regardless of what happens below
        self._handled.add(key)

        fv = fair_value(state.history, anchor_ts)
        if fv is None:
            if self.recorder is not None:
                self._record(state, session, None, None, 0, "no_fair_value",
                             "no prior bar to take a fair value from")
            return []  # no prior bar (e.g. very start of the dataset) -- can't compute fair value
        _, fair_value_price = fv

        direction = self._spike_direction(state, anchor_ts, fair_value_price)
        if direction == 0:
            if self.recorder is not None:
                self._record(state, session, anchor_ts, fair_value_price, 0, "no_clear_spike",
                             "no clear spike (close level with the reference)")
            return []  # no clear spike -- skip this session-open

        side = Side.LONG if direction > 0 else Side.SHORT
        order = Order(
            ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.MARKET,
            contracts=self.config.contracts, sl_points=self.config.sl_points,
            tp_points=self.config.tp_points, reason=f"continuation:{session}",
        )
        if self.recorder is not None:
            self._record(state, session, anchor_ts, fair_value_price, direction, "continuation_entry", None, order)
        return [order]

    def _spike_diff(self, state: BarState, anchor_ts: pd.Timestamp, fair_value_price: float) -> Optional[float]:
        if self.config.direction_method == "close_vs_fair_value":
            return state.bar.close - fair_value_price
        # window_displacement
        window = _bars_from(state.history, anchor_ts)
        if len(window) == 0:
            return None
        window_open = float(window.iloc[0]["open"])
        return state.bar.close - window_open

    def _spike_direction(self, state: BarState, anchor_ts: pd.Timestamp, fair_value_price: float) -> int:
        diff = self._spike_diff(state, anchor_ts, fair_value_price)
        if diff is None:
            return 0
        return 1 if diff > 0 else (-1 if diff < 0 else 0)

    def _record(
        self, state: BarState, session: str, anchor_ts: Optional[pd.Timestamp], fair_value_price: Optional[float],
        direction: int, code: str, why: Optional[str], order: Optional[Order] = None,
    ) -> None:
        """Write what this attempt saw. Reads `state.history` (bars <= the decision bar) only."""
        cfg = self.config
        diff = None
        if anchor_ts is not None and fair_value_price is not None:
            diff = self._spike_diff(state, anchor_ts, fair_value_price)
        close = float(state.bar.close)
        spike = "up" if direction > 0 else ("down" if direction < 0 else "none")
        ref = "fair value" if cfg.direction_method == "close_vs_fair_value" else "window open"
        inputs = [
            inp("fair_value", "Fair value", fair_value_price, "price",
                used=cfg.direction_method == "close_vs_fair_value"),
            inp("close", "Close of the deciding bar", close, "price"),
            inp("spike_size", f"Spike (close vs {ref})", None if diff is None else float(diff), "pt"),
            inp("spike_direction", "Spike direction", spike, ""),
            inp("direction_method", "Direction method", cfg.direction_method, ""),
            inp("observation_window", "Observation window", cfg.observation_window_minutes, "min"),
            inp("atr_14", "ATR (14)", atr(state.history, 14), "pt", used=False),
        ]
        levels = []
        if fair_value_price is not None:
            levels.append(level("fair_value", "Fair value", fair_value_price, "fair_value"))
        head = f"{session_name(session)} open"
        if order is not None:
            side = "long" if order.side is Side.LONG else "short"
            label = (f"{head} · spike {spike} {abs(diff):,.2f} pt · continuation {side}"
                     f" · SL {fmt_points(cfg.sl_points)} pt / TP {cfg.rr:g}R")
            ord_rec = {"side": order.side.value, "contracts": int(order.contracts),
                       "sl_points": float(cfg.sl_points), "tp_points": float(cfg.tp_points), "rr": float(cfg.rr)}
            self.recorder.add(kind="entry", leg="continuation", session=session, trading_day=state.trading_day,
                              ts=state.bar.ts, code=code, label=label, short=f"{side} · continuation",
                              inputs=inputs, levels=levels, order=ord_rec)
        else:
            self.recorder.add(kind="skip", leg="continuation", session=session, trading_day=state.trading_day,
                              ts=state.bar.ts, code=code, label=f"{head} · {why} · skipped",
                              short=f"skip · {SKIP_SHORT[code]}", inputs=inputs, levels=levels)


# ============================== Leg 3: mean-reversion ========================

CompressionMethod = Literal["range", "atr"]
DirectionMode = Literal["fade_break", "join_break"]


def range_compression(bars: pd.DataFrame, lookback_bars: int) -> Optional[float]:
    """High-low range over the last `lookback_bars` bars, in points."""
    if len(bars) < lookback_bars:
        return None
    window = bars.iloc[-lookback_bars:]
    return float(window["high"].max() - window["low"].min())


def atr(bars: pd.DataFrame, lookback_bars: int) -> Optional[float]:
    """Average true range over the last `lookback_bars` bars, in points.

    Deliberately a hand-rolled numpy loop, not propbt.data.indicators.
    atr_series() (used for the viz backend's ATR(14) chart pane) --
    delegating there was tried and reverted: this is called once per bar in
    the backtest hot loop, and the vectorized pandas version's overhead
    (rolling/concat) is ~6.5x slower there (175-test suite: 20s -> 132s).
    Both compute the identical formula; test_indicators.py's
    test_atr_series_last_value_matches_scalar_atr cross-checks them.
    """
    if len(bars) < lookback_bars + 1:
        return None
    window = bars.iloc[-(lookback_bars + 1):]
    highs = window["high"].to_numpy()[1:]
    lows = window["low"].to_numpy()[1:]
    prev_closes = window["close"].to_numpy()[:-1]
    tr = np.maximum(highs - lows, np.maximum(np.abs(highs - prev_closes), np.abs(lows - prev_closes)))
    return float(tr.mean())


def volume_ratio(bars: pd.DataFrame, recent_bars: int, baseline_bars: int) -> Optional[float]:
    """recent average volume / longer-baseline average volume. <1 means
    volume has dried up relative to the baseline."""
    if len(bars) < baseline_bars:
        return None
    recent_avg = bars["volume"].iloc[-recent_bars:].mean()
    baseline_avg = bars["volume"].iloc[-baseline_bars:].mean()
    if baseline_avg == 0:
        return None
    return float(recent_avg / baseline_avg)


def is_consolidating(bars: pd.DataFrame, config: "MeanReversionConfig") -> bool:
    """Range/ATR compression below a threshold, optionally confirmed by
    volume below its rolling baseline. `bars` should be the window ENDING
    just before the candidate breakout bar (i.e. exclude the breakout bar
    itself -- it isn't part of the quiet period by definition)."""
    if config.compression_method == "range":
        compression = range_compression(bars, config.compression_lookback_bars)
    else:
        compression = atr(bars, config.compression_lookback_bars)
    if compression is None or compression > config.compression_threshold_points:
        return False

    if config.require_volume_confirmation:
        ratio = volume_ratio(bars, config.volume_lookback_bars, config.volume_baseline_bars)
        if ratio is None or ratio > config.volume_ratio_threshold:
            return False
    return True


def consolidation_reading(bars: pd.DataFrame, config: "MeanReversionConfig") -> Dict[str, object]:
    """What `is_consolidating` looked at, for the decision record (display only: the
    decision itself is `is_consolidating`'s). `bars` is the same window."""
    if config.compression_method == "range":
        compression = range_compression(bars, config.compression_lookback_bars)
    else:
        compression = atr(bars, config.compression_lookback_bars)
    ratio = None
    if config.require_volume_confirmation:
        ratio = volume_ratio(bars, config.volume_lookback_bars, config.volume_baseline_bars)
    name = config.compression_method
    thr = config.compression_threshold_points
    if compression is None:
        why = f"not enough bars for the {name}"
    elif compression > thr:
        why = f"{name} {compression:.2f} > {thr:g} pt"
    elif config.require_volume_confirmation and ratio is None:
        why = "no volume baseline yet"
    elif config.require_volume_confirmation and ratio > config.volume_ratio_threshold:
        why = f"{name} {compression:.2f} ≤ {thr:g} pt, volume {ratio:.2f} > {config.volume_ratio_threshold:g}"
    elif config.require_volume_confirmation:
        why = f"{name} {compression:.2f} ≤ {thr:g} pt, volume {ratio:.2f} ≤ {config.volume_ratio_threshold:g}"
    else:
        why = f"{name} {compression:.2f} ≤ {thr:g} pt"
    return {"compression": compression, "ratio": ratio, "why": why}


def most_recent_confirmed_swing(bars: pd.DataFrame, w: int) -> Tuple[Optional[float], Optional[float]]:
    """The most recent CONFIRMED swing high and swing low in `bars` (the
    last row is treated as "now"). A bar at position j is a confirmed swing
    high/low once w bars exist on both sides of it and it's the max/min
    high/low in that 2w+1-bar window. Independent search per side -- the
    most recent swing high and the most recent swing low need not be at the
    same bar.
    """
    m = len(bars)
    last_confirmable = m - 1 - w  # need w bars strictly after position j to confirm it
    if last_confirmable < w:
        return None, None

    highs = bars["high"].to_numpy()
    lows = bars["low"].to_numpy()
    swing_high: Optional[float] = None
    swing_low: Optional[float] = None
    for j in range(last_confirmable, w - 1, -1):
        lo, hi = j - w, j + w + 1
        if swing_high is None and highs[j] == highs[lo:hi].max():
            swing_high = float(highs[j])
        if swing_low is None and lows[j] == lows[lo:hi].min():
            swing_low = float(lows[j])
        if swing_high is not None and swing_low is not None:
            break
    return swing_high, swing_low


@dataclass(frozen=True)
class MeanReversionConfig:
    sessions: Tuple[str, ...]
    max_trades_per_session: int
    compression_method: CompressionMethod
    compression_lookback_bars: int
    compression_threshold_points: float
    require_volume_confirmation: bool
    volume_lookback_bars: int
    volume_baseline_bars: int
    volume_ratio_threshold: float
    swing_lookback_bars: int
    direction_mode: DirectionMode
    contracts: int
    sl_points: float
    rr: float

    def __post_init__(self) -> None:
        if self.rr not in ALLOWED_RR:
            raise ValueError(f"rr must be one of {ALLOWED_RR}, got {self.rr}")
        if self.max_trades_per_session < 1:
            raise ValueError("max_trades_per_session must be >= 1")
        if self.compression_method not in ("range", "atr"):
            raise ValueError(f"Unknown compression_method {self.compression_method!r}")
        if self.compression_lookback_bars < 2:
            raise ValueError("compression_lookback_bars must be >= 2")
        if self.compression_threshold_points <= 0:
            raise ValueError("compression_threshold_points must be positive")
        if self.swing_lookback_bars < 1:
            raise ValueError("swing_lookback_bars must be >= 1")
        if self.direction_mode not in ("fade_break", "join_break"):
            raise ValueError(f"Unknown direction_mode {self.direction_mode!r}")
        if self.sl_points <= 0:
            raise ValueError("sl_points must be positive")
        if self.contracts <= 0:
            raise ValueError("contracts must be positive")
        if self.require_volume_confirmation and self.volume_baseline_bars <= self.volume_lookback_bars:
            raise ValueError("volume_baseline_bars must be longer than volume_lookback_bars")

    @property
    def tp_points(self) -> float:
        return self.sl_points * self.rr


class MeanReversionLeg:
    """Strategy: on_bar(state) -> orders (propbt/strategy/base.py)."""

    def __init__(
        self, config: MeanReversionConfig, sessions_config: SessionsConfig,
        recorder: Optional[DecisionLog] = None,
    ):
        self.config = config
        self.sessions_config = sessions_config
        self.recorder = recorder   # write-only, see SessionOpenContinuation
        self._trade_count: Dict[Tuple[dt.date, str], int] = {}
        self._last_broken_level: Dict[Tuple[dt.date, str], float] = {}
        # recorder only: the levels already noted as "broke structure after the cap"
        self._capped_seen: Dict[Tuple[dt.date, str], float] = {}

    def on_bar(self, state: BarState) -> List[Order]:
        session = state.bar.session
        if session is None or session not in self.config.sessions:
            return []

        key = (state.trading_day, session)
        if self._trade_count.get(key, 0) >= self.config.max_trades_per_session:
            if self.recorder is not None:
                self._note_capped(state, session, key)
            return []

        anchor_ts = session_anchor_utc(state.trading_day, session, self.sessions_config)
        if state.bar.ts < anchor_ts:
            return []  # defensive; tag_sessions windows shouldn't allow this
        session_bars = _bars_from(state.history, anchor_ts)

        swing_high, swing_low = most_recent_confirmed_swing(session_bars, self.config.swing_lookback_bars)
        close = state.bar.close
        if swing_high is not None and close > swing_high:
            bos_direction, level = 1, swing_high
        elif swing_low is not None and close < swing_low:
            bos_direction, level = -1, swing_low
        else:
            return []  # no break of structure right now

        if self._last_broken_level.get(key) == level:
            return []  # already handled (traded or skipped) this exact swing level
        self._last_broken_level[key] = level

        consolidating = is_consolidating(session_bars.iloc[:-1], self.config)
        if not consolidating:
            if self.recorder is not None:
                self._record(state, session, anchor_ts, session_bars, swing_high, swing_low,
                             bos_direction, level, "no_consolidation")
            return []  # broke structure, but there wasn't a genuine consolidation into it

        self._trade_count[key] = self._trade_count.get(key, 0) + 1

        if self.config.direction_mode == "fade_break":
            side = Side.SHORT if bos_direction > 0 else Side.LONG
        else:  # join_break
            side = Side.LONG if bos_direction > 0 else Side.SHORT

        order = Order(
            ts=state.bar.ts, symbol=state.symbol, side=side, order_type=OrderType.MARKET,
            contracts=self.config.contracts, sl_points=self.config.sl_points,
            tp_points=self.config.tp_points, reason=f"mean_reversion:{session}",
        )
        if self.recorder is not None:
            self._record(state, session, anchor_ts, session_bars, swing_high, swing_low,
                         bos_direction, level, "mean_reversion_entry", order)
        return [order]

    def _note_capped(self, state: BarState, session: str, key: Tuple[dt.date, str]) -> None:
        """Recorder only: a break of structure after the session's trade cap is a decision
        the leg did not take; note it once per level. Touches none of the leg's own state."""
        anchor_ts = session_anchor_utc(state.trading_day, session, self.sessions_config)
        if state.bar.ts < anchor_ts:
            return
        session_bars = _bars_from(state.history, anchor_ts)
        swing_high, swing_low = most_recent_confirmed_swing(session_bars, self.config.swing_lookback_bars)
        close = state.bar.close
        if swing_high is not None and close > swing_high:
            bos_direction, level_price = 1, swing_high
        elif swing_low is not None and close < swing_low:
            bos_direction, level_price = -1, swing_low
        else:
            return
        if self._capped_seen.get(key) == level_price:
            return
        self._capped_seen[key] = level_price
        self._record(state, session, anchor_ts, session_bars, swing_high, swing_low,
                     bos_direction, level_price, "session_cap")

    def _record(
        self, state: BarState, session: str, anchor_ts: pd.Timestamp, session_bars: pd.DataFrame,
        swing_high: Optional[float], swing_low: Optional[float], bos_direction: int, broken: float,
        code: str, order: Optional[Order] = None,
    ) -> None:
        """Write what this break of structure saw. Reads `state.history` only."""
        cfg = self.config
        reading = consolidation_reading(session_bars.iloc[:-1], cfg)
        close = float(state.bar.close)
        way = "up" if bos_direction > 0 else "down"
        taken = self._trade_count.get((state.trading_day, session), 0)
        fv = fair_value(state.history, anchor_ts)
        inputs = [
            inp("close", "Close of the deciding bar", close, "price"),
            inp("break_direction", "Break of structure", way, ""),
            inp("break_level", "Level broken", float(broken), "price"),
            inp("swing_high", "Swing high", swing_high, "price"),
            inp("swing_low", "Swing low", swing_low, "price"),
            inp("swing_lookback", "Swing confirmation", cfg.swing_lookback_bars, "bars"),
            inp("compression", f"{'ATR' if cfg.compression_method == 'atr' else 'Range'} over {cfg.compression_lookback_bars} bars",
                reading["compression"], "pt"),
            inp("compression_threshold", "Quiet if at most", float(cfg.compression_threshold_points), "pt"),
            inp("volume_ratio", f"Volume, last {cfg.volume_lookback_bars} vs {cfg.volume_baseline_bars} bars",
                reading["ratio"], "x", used=cfg.require_volume_confirmation),
            inp("volume_ratio_threshold", "Dried up if at most", float(cfg.volume_ratio_threshold), "x",
                used=cfg.require_volume_confirmation),
            inp("trades_this_session", "Trades this session", taken, ""),
            inp("max_trades", "Cap per session", cfg.max_trades_per_session, ""),
            inp("direction_mode", "Direction mode", cfg.direction_mode, ""),
            inp("fair_value", "Fair value", None if fv is None else fv[1], "price", used=False),
        ]
        levels = [level("break", "Level broken", broken, "bos")]
        if swing_high is not None:
            levels.append(level("swing_high", "Swing high", swing_high, "swing"))
        if swing_low is not None:
            levels.append(level("swing_low", "Swing low", swing_low, "swing"))
        if fv is not None:
            levels.append(level("fair_value", "Fair value", fv[1], "fair_value"))
        head = f"{session_name(session)} · break {way} of {fmt_price(broken)}"
        if order is not None:
            side = "long" if order.side is Side.LONG else "short"
            verb = "fade" if cfg.direction_mode == "fade_break" else "join"
            label = (f"{head} · consolidated ({reading['why']}) · {verb} {side}"
                     f" · SL {fmt_points(cfg.sl_points)} pt / TP {cfg.rr:g}R")
            ord_rec = {"side": order.side.value, "contracts": int(order.contracts),
                       "sl_points": float(cfg.sl_points), "tp_points": float(cfg.tp_points), "rr": float(cfg.rr)}
            self.recorder.add(kind="entry", leg="mean_reversion", session=session, trading_day=state.trading_day,
                              ts=state.bar.ts, code=code, label=label, short=f"{side} · {verb} break",
                              inputs=inputs, levels=levels, order=ord_rec)
            return
        if code == "session_cap":
            why = f"session cap reached ({taken}/{cfg.max_trades_per_session})"
        else:
            why = f"not consolidated ({reading['why']})"
        self.recorder.add(kind="skip", leg="mean_reversion", session=session, trading_day=state.trading_day,
                          ts=state.bar.ts, code=code, label=f"{head} · {why} · skipped",
                          short=f"skip · {SKIP_SHORT[code]}", inputs=inputs, levels=levels)


# ============================== combined strategy + config ==================

class SessionOpenStrategy:
    """Combines whichever of the two legs are enabled. Strategy:
    on_bar(state) -> orders (propbt/strategy/base.py)."""

    def __init__(
        self,
        continuation: Optional[SessionOpenContinuation] = None,
        mean_reversion: Optional[MeanReversionLeg] = None,
    ):
        self.continuation = continuation
        self.mean_reversion = mean_reversion

    def on_bar(self, state: BarState) -> List[Order]:
        orders: List[Order] = []
        if self.continuation is not None:
            orders.extend(self.continuation.on_bar(state))
        if self.mean_reversion is not None:
            orders.extend(self.mean_reversion.on_bar(state))
        return orders


@dataclass(frozen=True)
class SessionOpenRunConfig:
    symbol: str
    start: str
    end: str
    continuation: Optional[ContinuationConfig]
    mean_reversion: Optional[MeanReversionConfig]


def load_session_open_config(path: str) -> SessionOpenRunConfig:
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return parse_session_open_config(raw)


def parse_session_open_config(raw: dict) -> SessionOpenRunConfig:
    """The `legs.continuation` / `legs.mean_reversion` / `backtest` sections of an
    already-loaded strategy config (so a stored snapshot can be run as it was)."""
    legs = raw["legs"]

    continuation_cfg = None
    c = legs.get("continuation")
    if c and c.get("enabled", False):
        direction, risk = c["direction"], c["risk"]
        continuation_cfg = ContinuationConfig(
            sessions=tuple(c["sessions"]),
            direction_method=direction["method"],
            observation_window_minutes=int(direction["observation_window_minutes"]),
            contracts=int(risk["contracts"]),
            sl_points=float(risk["sl_points"]),
            rr=float(risk["rr"]),
        )

    mean_reversion_cfg = None
    m = legs.get("mean_reversion")
    if m and m.get("enabled", False):
        cons, swing, risk = m["consolidation"], m["swing"], m["risk"]
        mean_reversion_cfg = MeanReversionConfig(
            sessions=tuple(m["sessions"]),
            max_trades_per_session=int(m["max_trades_per_session"]),
            compression_method=cons["compression_method"],
            compression_lookback_bars=int(cons["lookback_bars"]),
            compression_threshold_points=float(cons["threshold_points"]),
            require_volume_confirmation=bool(cons["require_volume_confirmation"]),
            volume_lookback_bars=int(cons["volume_lookback_bars"]),
            volume_baseline_bars=int(cons["volume_baseline_bars"]),
            volume_ratio_threshold=float(cons["volume_ratio_threshold"]),
            swing_lookback_bars=int(swing["lookback_bars"]),
            direction_mode=m["direction_mode"],
            contracts=int(risk["contracts"]),
            sl_points=float(risk["sl_points"]),
            rr=float(risk["rr"]),
        )

    bt = raw["backtest"]
    return SessionOpenRunConfig(
        symbol=raw["symbol"], start=str(bt["start"]), end=str(bt["end"]),
        continuation=continuation_cfg, mean_reversion=mean_reversion_cfg,
    )


def build_strategy(
    run_config: SessionOpenRunConfig, sessions_config: SessionsConfig, recorder: Optional[DecisionLog] = None,
) -> SessionOpenStrategy:
    continuation = (
        SessionOpenContinuation(run_config.continuation, sessions_config, recorder)
        if run_config.continuation is not None else None
    )
    mean_reversion = (
        MeanReversionLeg(run_config.mean_reversion, sessions_config, recorder)
        if run_config.mean_reversion is not None else None
    )
    return SessionOpenStrategy(continuation=continuation, mean_reversion=mean_reversion)
