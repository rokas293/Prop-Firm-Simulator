"""The signal cache: what the real session-open legs decide on every in-sample bar, recorded once with the
real engine, plus one array of bars per instrument for the simulator to walk.

Why one recording is enough for every config, seed and start date: the legs never read positions or the
account, their state is keyed by (trading day, session), and the engine only stops calling them for the rest
of a locked trading day. The parity job tests this against the real legs from many start dates.

A chunk is one month of wall-clock trading days, so a killed run resumes where it stopped.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Dict, List, Sequence, Tuple

import numpy as np
import pandas as pd

from propbt.config import ContractSpec, PropRulesConfig, SessionsConfig
from propbt.data.sessions import session_anchor_utc, tag_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.convention import V3
from propbt.engine.events import Order
from propbt.engine.restrictions import HoldingRule, next_close_after, next_reopen_after, restrictions_for
from propbt.research.pass_lab.guard import assert_in_sample, in_sample_cut
from propbt.research.pass_lab.policy import STRATEGY_CONFIG_PATH
from propbt.strategy.base import BarState, Strategy
from propbt.strategy.session_open import build_strategy, load_session_open_config

SESSION_CODE = {"globex_reopen": 0, "asia": 1, "london": 2, "ny": 3}
LEG_CONTINUATION = 0
LEG_MEAN_REVERSION = 1
_MINUTE_NS = 60_000_000_000


class SignalRecorder:
    """Strategy that notes every order the legs want and places none."""

    def __init__(self, inner: Strategy):
        self.inner = inner
        self.rows: List[Tuple[int, int, int, float]] = []

    def on_bar(self, state: BarState) -> List[Order]:
        for order in self.inner.on_bar(state):
            leg = LEG_CONTINUATION if order.reason.startswith("continuation") else LEG_MEAN_REVERSION
            self.rows.append((order.ts.value, leg, order.side.sign, float(order.sl_points)))
        return []


def real_legs(sessions_config: SessionsConfig) -> Strategy:
    return build_strategy(load_session_open_config(str(STRATEGY_CONFIG_PATH)), sessions_config)


def unconstrained(rules: PropRulesConfig) -> PropRulesConfig:
    """R1's `_unconstrained`: the Combine can neither end nor lock, so the legs are called on every bar."""
    return dataclasses.replace(
        rules, profit_target=1e12, mll_initial_offset=1e12, mll_freeze_trigger_balance=None, mll_freeze_floor=None,
        daily_loss_limit=None, consistency_max_pct=None, mll_type="static",
    )


def record_signals(
    df: pd.DataFrame, symbol: str, first_day: dt.date, end_ts: pd.Timestamp, contracts: Dict[str, ContractSpec],
    rules: PropRulesConfig, sessions_config: SessionsConfig, warmup_days: int = 5,
) -> List[Tuple[int, int, int, float]]:
    """Every (decision ts ns, leg, side, stop points) from `first_day`'s open up to `end_ts`, in order."""
    start_ts = session_anchor_utc(first_day, "globex_reopen", sessions_config)
    window = df.loc[(df.index >= start_ts - pd.Timedelta(days=warmup_days)) & (df.index < end_ts)]
    assert_in_sample(window, sessions_config)
    recorder = SignalRecorder(real_legs(sessions_config))
    run_backtest(
        window, symbol=symbol, strategy=recorder, contracts=contracts, prop_rules_config=unconstrained(rules),
        sessions_config=sessions_config, trading_start_ts=start_ts, convention=V3,
    )
    return recorder.rows


def bar_chunk(df: pd.DataFrame, start_ts: pd.Timestamp, end_ts: pd.Timestamp, sessions_config: SessionsConfig) -> Dict[str, np.ndarray]:
    """The bars the engine would walk in [start_ts, end_ts), halt bars skipped as the stepper skips them.
    `label` is the ENGINE's trading day (phantom days included); `wall_day` is the real one."""
    window = df.loc[(df.index >= start_ts) & (df.index < end_ts)]
    assert_in_sample(window, sessions_config)
    tagged = tag_sessions(window, sessions_config)
    real = tagged["trading_day"].notna().to_numpy()
    tagged = tagged[real]
    ny = tagged.index.tz_convert(sessions_config.timezone)
    wall = ny.tz_localize(None).normalize()
    is_next = (ny.hour * 60 + ny.minute) >= sessions_config.trading_day_boundary.reopen_hour * 60
    wall = wall.where(~is_next, wall + pd.Timedelta(days=1))
    return {
        "ts_ns": tagged.index.as_unit("ns").asi8,
        "open": tagged["open"].to_numpy(np.float64),
        "high": tagged["high"].to_numpy(np.float64),
        "low": tagged["low"].to_numpy(np.float64),
        "close": tagged["close"].to_numpy(np.float64),
        "label": np.array([d.toordinal() for d in tagged["trading_day"]], dtype=np.int32),
        "wall_day": np.array([d.toordinal() for d in wall.date], dtype=np.int32),
        "session": np.array([SESSION_CODE[s] for s in tagged["session"]], dtype=np.int8),
    }


def holding_flags(ts_ns: np.ndarray, rule: HoldingRule) -> Dict[str, np.ndarray]:
    """The engine's holding rule as per-bar flags, built from its own functions (step numbers: stepper.py):
      flat_before      a close fell in the gap before this bar: step 0 flattens at the previous bar,
      flat_end         a close lands at this bar's end: step 3b flattens at this bar's close,
      entry_refused    an order filling on this bar is refused (from a close to the next reopen),
      decision_blocked PassLabPolicy takes no decision here (the same test at this bar's end)."""
    first = pd.Timestamp(int(ts_ns[0]), tz="UTC")
    last = pd.Timestamp(int(ts_ns[-1]), tz="UTC") + pd.Timedelta(days=1)
    closes, reopens = [], []
    close = next_close_after(rule, first - pd.Timedelta(days=9))
    while close is not None and close <= last:
        closes.append(close.value)
        reopens.append(next_reopen_after(close).value)
        close = next_close_after(rule, close)
    closes_ns, reopens_ns = np.array(closes, dtype=np.int64), np.array(reopens, dtype=np.int64)

    def refused(at: np.ndarray) -> np.ndarray:
        i = np.searchsorted(closes_ns, at, side="right") - 1
        return (i >= 0) & (at < reopens_ns[np.maximum(i, 0)])

    def any_close_between(after: np.ndarray, upto: np.ndarray) -> np.ndarray:
        """Is there a close c with after < c <= upto?"""
        return np.searchsorted(closes_ns, upto, side="right") > np.searchsorted(closes_ns, after, side="right")

    prev_end = np.concatenate(([ts_ns[0]], ts_ns[:-1] + _MINUTE_NS))
    return {
        "flat_before": any_close_between(prev_end, ts_ns),
        "flat_end": any_close_between(ts_ns, ts_ns + _MINUTE_NS),
        "entry_refused": refused(ts_ns),
        "decision_blocked": refused(ts_ns + _MINUTE_NS),
    }


def merge_chunks(chunks: Sequence[Dict[str, np.ndarray]], rules: PropRulesConfig) -> Tuple[Dict[str, np.ndarray], Dict[str, np.ndarray]]:
    """One bars dict and one signals dict from the month chunks, in time order."""
    bar_fields = ("ts_ns", "open", "high", "low", "close", "label", "wall_day", "session")
    bars = {f: np.concatenate([c[f] for c in chunks]) for f in bar_fields}
    ts_ns = bars["ts_ns"]
    if np.any(np.diff(ts_ns) <= 0):
        raise ValueError("bar chunks overlap or are out of order")
    if ts_ns[-1] >= in_sample_cut().value:
        raise ValueError("bar chunks reach past the in-sample cut")
    bars.update(holding_flags(ts_ns, restrictions_for(rules).holding))

    sig_ts = np.concatenate([c["sig_ts_ns"] for c in chunks])
    if np.any(np.diff(sig_ts) < 0):
        raise ValueError("signal chunks are out of order")
    bar_i = np.searchsorted(ts_ns, sig_ts)
    if len(sig_ts) and (bar_i.max() >= len(ts_ns) or np.any(ts_ns[bar_i] != sig_ts)):
        raise ValueError("a signal's decision time is not a bar in the cache")
    signals = {
        "bar_i": bar_i.astype(np.int32),
        "ts_ns": sig_ts,
        "leg": np.concatenate([c["sig_leg"] for c in chunks]).astype(np.int8),
        "side": np.concatenate([c["sig_side"] for c in chunks]).astype(np.int8),
        "sl_points": np.concatenate([c["sig_sl"] for c in chunks]).astype(np.float64),
    }
    return bars, signals
