"""The fast Combine simulator (docs/experiments/E2_prereg.md sections 6 and 8): the engine's per-bar loop with
PassLabPolicy, for one size of account, over the cached bars and signals.

This is a second implementation of engine rules, so it is only trusted through parity
(`propbt/research/pass_lab/parity.py`). `_attempt` follows EngineStepper._process step by step and keeps
the engine's order of floating-point operations, including where the engine is arguably wrong:
  * the tracker closes a day with the balance it was last told (`last_balance`), so a flatten the tracker has
    not seen yet lands on the next day (known issue 1, counted as EV_STALE_EOD),
  * the engine's `label` splits a fall-back Sunday night in two (known issue 2, EV_PHANTOM_*).

The one thing it does differently is skip bars: while flat, with no order waiting and nothing the tracker
has not seen, a bar changes nothing until the next signal or the next trading day, so the loop jumps there.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

import numpy as np
from numba import njit

from propbt.config import ContractSpec, PropRulesConfig
from propbt.research.pass_lab.grid import PassLabConfig, max_micros, rules_for, size_for

SESSION_NY = 3     # signals.SESSION_CODE["ny"]

STATUS_PASSED = 0
STATUS_FAILED = 1
STATUS_INCOMPLETE = 2

EV_DLL_LOCK_WITH_POSITION = 1
EV_MLL_CROSSING_FLATTEN = 2
EV_DELAYED_CONSISTENCY_PASS = 4
EV_SAME_BAR_ENTRY_EXIT = 8
EV_FLAT_END_FLATTEN = 16
EV_GAP_FLATTEN = 32
EV_STALE_EOD = 64
EV_PHANTOM_CROSSED = 128
EV_PHANTOM_TRADE = 256
EV_DLL_LOCK = 512
EV_TARGET_HIT = 1024

EVENT_NAMES = {
    EV_DLL_LOCK: "dll_lock",
    EV_TARGET_HIT: "target_hit",
    EV_DLL_LOCK_WITH_POSITION: "dll_lock_with_position",
    EV_MLL_CROSSING_FLATTEN: "mll_crossing_flatten",
    EV_DELAYED_CONSISTENCY_PASS: "target_hit_then_later_consistency_pass",
    EV_SAME_BAR_ENTRY_EXIT: "same_bar_entry_and_exit",
    EV_FLAT_END_FLATTEN: "flat_by_flatten",
    EV_GAP_FLATTEN: "gap_day_flatten",
    EV_STALE_EOD: "stale_eod_balance",
    EV_PHANTOM_CROSSED: "phantom_night_crossed_alive",
    EV_PHANTOM_TRADE: "phantom_night_trade",
}

_TWO_63 = np.uint64(63)


def _splitmix64(x: np.ndarray) -> np.ndarray:
    x = x + np.uint64(0x9E3779B97F4A7C15)
    z = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
    z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
    return z ^ (z >> np.uint64(31))


def null_sides(seed: int, ts_ns: np.ndarray) -> np.ndarray:
    """policy.null_side over an array: +1 long, -1 short."""
    mixed = _splitmix64(np.array([seed], dtype=np.uint64))[0]
    flips = _splitmix64(mixed ^ ts_ns.astype(np.uint64)) >> _TWO_63
    return np.where(flips == 1, 1, -1).astype(np.int8)


@dataclass(frozen=True)
class Market:
    """One instrument's arrays, ready for the simulator."""
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    label: np.ndarray
    phantom: np.ndarray
    next_label_i: np.ndarray
    flat_before: np.ndarray
    flat_end: np.ndarray
    entry_refused: np.ndarray
    decision_blocked: np.ndarray
    session: np.ndarray
    ts_ns: np.ndarray


def make_market(bars: Dict[str, np.ndarray]) -> Market:
    label = bars["label"]
    n = len(label)
    changes = np.flatnonzero(np.diff(label)) + 1
    next_label_i = np.full(n, n, dtype=np.int32)
    next_label_i[:n] = np.append(changes, n)[np.searchsorted(changes, np.arange(n), side="right")]
    return Market(
        open=bars["open"], high=bars["high"], low=bars["low"], close=bars["close"], label=label,
        phantom=bars["label"] != bars["wall_day"], next_label_i=next_label_i,
        flat_before=bars["flat_before"], flat_end=bars["flat_end"], entry_refused=bars["entry_refused"],
        decision_blocked=bars["decision_blocked"], session=bars["session"], ts_ns=bars["ts_ns"],
    )


@dataclass(frozen=True)
class SignalArrays:
    """The signals one run can take: at most one per bar, already sized, directed and filtered by arm."""
    bar_i: np.ndarray
    side: np.ndarray
    contracts: np.ndarray
    sl_points: np.ndarray
    tp_points: np.ndarray
    cap_binds: np.ndarray
    floor_overshoots: np.ndarray


def first_per_bar(signals: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """The policy only ever looks at a bar's first signal (continuation, when both legs fire)."""
    keep = np.concatenate(([True], np.diff(signals["bar_i"]) != 0)) if len(signals["bar_i"]) else np.zeros(0, dtype=bool)
    return {name: values[keep] for name, values in signals.items()}


def arm_signals(first: Dict[str, np.ndarray], session: np.ndarray, arm: str) -> Dict[str, np.ndarray]:
    if arm == "first_signal":
        return first
    keep = session[first["bar_i"]] == SESSION_NY
    return {name: values[keep] for name, values in first.items()}


def run_signals(
    arm: Dict[str, np.ndarray], config: PassLabConfig, spec: ContractSpec, max_contracts: int, null_seed: Optional[int],
) -> SignalArrays:
    """Size, direct and set the target of one run's signals. Sizing is per distinct stop."""
    n = len(arm["bar_i"])
    contracts = np.zeros(n, dtype=np.int32)
    cap = np.zeros(n, dtype=bool)
    floor = np.zeros(n, dtype=bool)
    for stop in np.unique(arm["sl_points"]):
        size = size_for(config.risk_usd, float(stop), spec.point_value, max_contracts)
        mask = arm["sl_points"] == stop
        contracts[mask], cap[mask], floor[mask] = size.contracts, size.cap_binds, size.floor_overshoots
    side = arm["side"] if null_seed is None else null_sides(null_seed, arm["ts_ns"])
    return SignalArrays(
        bar_i=arm["bar_i"], side=side, contracts=contracts, sl_points=arm["sl_points"],
        tp_points=arm["sl_points"] * config.target_r, cap_binds=cap, floor_overshoots=floor,
    )


@dataclass(frozen=True)
class Terms:
    """Account, cost and config numbers as plain floats. -1.0 means "this rule is off"."""
    start_balance: float
    profit_target: float
    mll_offset: float
    freeze_trigger: float
    freeze_floor: float
    daily_loss_limit: float
    consistency: float
    point_value: float
    slip_points: float
    commission: float
    max_trades: int
    profit_stop: float


def make_terms(config: PassLabConfig, base: PropRulesConfig, spec: ContractSpec, slippage_ticks: int) -> Terms:
    rules = rules_for(config, base)
    return Terms(
        start_balance=rules.start_balance, profit_target=rules.profit_target, mll_offset=rules.mll_initial_offset,
        freeze_trigger=rules.mll_freeze_trigger_balance, freeze_floor=rules.mll_freeze_floor,
        daily_loss_limit=-1.0 if rules.daily_loss_limit is None else rules.daily_loss_limit,
        consistency=rules.consistency_max_pct, point_value=spec.point_value,
        slip_points=slippage_ticks * spec.tick_size, commission=rules.commissions[spec.symbol],
        max_trades=config.max_trades, profit_stop=-1.0 if config.profit_stop is None else config.profit_stop,
    )


@njit(cache=True)
def _attempt(
    o, h, l, c, label, phantom, next_label_i, flat_before, flat_end, entry_refused, decision_blocked, session,
    sig_bar, sig_side, sig_contracts, sig_sl, sig_tp, sig_cap, sig_floor,
    first_bar, end_bar,
    start_balance, profit_target, mll_offset, freeze_trigger, freeze_floor, dll, consistency,
    pv, slip, commission, max_trades, profit_stop,
    out_int, by_session,
):
    """One Combine attempt over bars [first_bar, end_bar). Returns the final balance; `out_int` receives
    status, end bar, day logs, entries, stop, target, daily-lock, MLL and session-close fills, rejections, events,
    cap binds, floor overshoots, long entries."""
    realized = 0.0
    # position
    pos_sign = 0
    pos_contracts = 0
    pos_entry = 0.0
    pos_sl = 0.0
    pos_tp = 0.0
    pos_entry_i = -1
    # order waiting for the next bar: an index into the signal arrays
    pending = -1
    # tracker
    floor = start_balance - mll_offset
    frozen = False
    current_label = -1
    day_start = start_balance
    locked = False
    last_balance = start_balance
    best_closed = -np.inf
    target_hit = False
    n_days = 0
    # policy
    policy_label = -1
    day_open = 0.0
    orders_today = 0
    # counts
    n_entries = n_sl = n_tp = n_lock = n_mll = n_close = n_rejected = 0
    n_cap = n_floor = n_long = 0
    events = 0
    status = STATUS_INCOMPLETE
    end_i = -1

    sig_i = int(np.searchsorted(sig_bar, first_bar))
    n_sig = len(sig_bar)
    i = first_bar
    prev_i = -1

    while i < end_bar:
        # ---- 0. a close that fell in a gap before this bar: flat at the previous bar's close ----
        if flat_before[i] and prev_i >= 0:
            if pos_sign != 0:
                exit_price = c[prev_i] + (-pos_sign * slip)
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                realized += pnl
                realized -= commission * pos_contracts
                pos_sign = 0
                n_close += 1
                events |= EV_GAP_FLATTEN
            pending = -1

        # ---- 1. fills, from this bar's OHLC only ----
        balance_start = start_balance + realized
        worst_seen = np.inf          # the exposures' worst points, relative to where each began
        balance_now = balance_start
        if pos_sign != 0:
            hit_sl = (pos_sign == 1 and l[i] <= pos_sl) or (pos_sign == -1 and h[i] >= pos_sl)
            hit_tp = (pos_sign == 1 and h[i] >= pos_tp) or (pos_sign == -1 and l[i] <= pos_tp)
            adv = l[i] if pos_sign == 1 else h[i]
            f_adv = pos_sign * (adv - pos_entry) * pv * pos_contracts
            if hit_sl or hit_tp:
                if hit_sl:
                    exit_price = pos_sl + (-pos_sign * slip)
                    n_sl += 1
                else:
                    exit_price = pos_tp
                    n_tp += 1
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                fee = commission * pos_contracts
                realized += pnl
                realized -= fee
                w = pnl if hit_sl else min(f_adv, pnl)
                worst_seen = min(worst_seen, balance_start + w)
                balance_now = balance_start + pnl - fee
                pos_sign = 0
            else:
                f_close = pos_sign * (c[i] - pos_entry) * pv * pos_contracts
                worst_seen = min(worst_seen, balance_start + min(f_adv, f_close))

        if pending >= 0:
            s = pending
            pending = -1
            if entry_refused[i]:
                n_rejected += 1
            elif pos_sign != 0:
                n_rejected += 1
            else:
                sign = int(sig_side[s])
                pos_contracts = int(sig_contracts[s])
                pos_entry = o[i] + sign * slip
                pos_sl = pos_entry - sign * sig_sl[s]
                pos_tp = pos_entry + sign * sig_tp[s]
                pos_sign = sign
                pos_entry_i = i
                n_entries += 1
                n_cap += int(sig_cap[s])
                n_floor += int(sig_floor[s])
                if sign == 1:
                    n_long += 1
                by_session[session[sig_bar[s]]] += 1
                if phantom[i]:
                    events |= EV_PHANTOM_TRADE
                hit_sl = (sign == 1 and l[i] <= pos_sl) or (sign == -1 and h[i] >= pos_sl)
                hit_tp = (sign == 1 and h[i] >= pos_tp) or (sign == -1 and l[i] <= pos_tp)
                adv = l[i] if sign == 1 else h[i]
                f_adv = sign * (adv - pos_entry) * pv * pos_contracts
                if hit_sl or hit_tp:
                    if hit_sl:
                        exit_price = pos_sl + (-sign * slip)
                        n_sl += 1
                    else:
                        exit_price = pos_tp
                        n_tp += 1
                    pnl = sign * (exit_price - pos_entry) * pv * pos_contracts
                    realized += pnl
                    realized -= commission * pos_contracts
                    w = pnl if hit_sl else min(f_adv, pnl)
                    worst_seen = min(worst_seen, balance_now + w)
                    pos_sign = 0
                    events |= EV_SAME_BAR_ENTRY_EXIT
                else:
                    f_close = sign * (c[i] - pos_entry) * pv * pos_contracts
                    worst_seen = min(worst_seen, balance_now + min(f_adv, f_close))

        # ---- 2. mark to market at this bar's close ----
        balance = start_balance + realized
        if pos_sign != 0:
            equity = balance + (0.0 + pos_sign * (c[i] - pos_entry) * pv * pos_contracts)
        else:
            equity = balance

        # ---- 3. prop rules, judged at the bar's worst point ----
        worst = min(equity, worst_seen)
        if label[i] != current_label:
            if current_label != -1:
                if last_balance != balance_start:
                    events |= EV_STALE_EOD
                # PropRulesTracker._close_day, with the balance the tracker was last told
                daily_pnl = last_balance - day_start
                best_closed = max(best_closed, daily_pnl)
                n_days += 1
                if not frozen:
                    floor = max(floor, last_balance - mll_offset)
                    if last_balance >= freeze_trigger:
                        frozen = True
                        floor = freeze_floor
            current_label = label[i]
            day_start = last_balance
            locked = False
            if phantom[i]:
                events |= EV_PHANTOM_CROSSED

        if worst <= floor:
            last_balance = balance
            if pos_sign != 0:
                crossing = pos_entry + (floor - (balance + 0.0)) / (pos_sign * pv * pos_contracts)
                if pos_entry_i < i:
                    crossing = min(crossing, o[i]) if pos_sign == 1 else max(crossing, o[i])
                price = min(c[i], crossing) if pos_sign == 1 else max(c[i], crossing)
                exit_price = price + (-pos_sign * slip)
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                realized += pnl
                realized -= commission * pos_contracts
                n_mll += 1
                events |= EV_MLL_CROSSING_FLATTEN
            status = STATUS_FAILED
            end_i = i
            break

        newly_locked = False
        if dll >= 0.0 and not locked and (worst - day_start) <= -dll:
            locked = True
            newly_locked = True

        passed = False
        total_profit = balance - start_balance
        if total_profit >= profit_target:
            current_day_pnl = balance - day_start
            best_day = max(current_day_pnl, best_closed)
            if best_day <= total_profit * consistency:
                passed = True
                if target_hit:
                    events |= EV_DELAYED_CONSISTENCY_PASS
            target_hit = True
            events |= EV_TARGET_HIT
        last_balance = balance

        if newly_locked:
            events |= EV_DLL_LOCK
            if pos_sign != 0:
                threshold = day_start - dll
                crossing = pos_entry + (threshold - (balance + 0.0)) / (pos_sign * pv * pos_contracts)
                if pos_entry_i < i:
                    crossing = min(crossing, o[i]) if pos_sign == 1 else max(crossing, o[i])
                price = min(c[i], crossing) if pos_sign == 1 else max(c[i], crossing)
                exit_price = price + (-pos_sign * slip)
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                realized += pnl
                realized -= commission * pos_contracts
                pos_sign = 0
                n_lock += 1
                events |= EV_DLL_LOCK_WITH_POSITION
            pending = -1

        if passed:
            status = STATUS_PASSED
            end_i = i
            break

        # ---- 3b. the close lands at this bar's end: flat at its close ----
        if flat_end[i]:
            if pos_sign != 0:
                exit_price = c[i] + (-pos_sign * slip)
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                realized += pnl
                realized -= commission * pos_contracts
                pos_sign = 0
                n_close += 1
                events |= EV_FLAT_END_FLATTEN
            pending = -1

        # ---- 4. PassLabPolicy.on_bar (the engine does not call the strategy while locked) ----
        while sig_i < n_sig and sig_bar[sig_i] < i:
            sig_i += 1
        if not locked:
            if label[i] != policy_label:
                policy_label = label[i]
                day_open = start_balance + realized
                orders_today = 0
            if sig_i < n_sig and sig_bar[sig_i] == i and pos_sign == 0 and orders_today < max_trades:
                stopped = profit_stop >= 0.0 and (start_balance + realized) - day_open >= profit_stop
                if not stopped and not decision_blocked[i]:
                    pending = sig_i
                    orders_today += 1

        # ---- next bar: skip ahead when nothing can happen before the next signal or trading day ----
        prev_i = i
        i += 1
        if pos_sign == 0 and pending < 0 and (start_balance + realized) == last_balance and i < end_bar:
            target = next_label_i[prev_i]
            if not locked and orders_today < max_trades and label[prev_i] == policy_label:
                k = sig_i
                while k < n_sig and sig_bar[k] < i:
                    k += 1
                if k < n_sig and sig_bar[k] < target:
                    target = sig_bar[k]
            if target > i:
                i = min(target, end_bar)
                if i < end_bar:
                    prev_i = i - 1

    final_balance = start_balance + realized
    if status != STATUS_FAILED:
        n_days += 1 if current_label != -1 else 0
    out_int[0] = status
    out_int[1] = end_i
    out_int[2] = n_days
    out_int[3] = n_entries
    out_int[4] = n_sl
    out_int[5] = n_tp
    out_int[6] = n_lock
    out_int[7] = n_mll
    out_int[8] = n_close
    out_int[9] = n_rejected
    out_int[10] = events
    out_int[11] = n_cap
    out_int[12] = n_floor
    out_int[13] = n_long
    return final_balance


@njit(cache=True)
def _attempts(
    o, h, l, c, label, phantom, next_label_i, flat_before, flat_end, entry_refused, decision_blocked, session,
    sig_bar, sig_side, sig_contracts, sig_sl, sig_tp, sig_cap, sig_floor,
    first_bars, end_bars,
    start_balance, profit_target, mll_offset, freeze_trigger, freeze_floor, dll, consistency,
    pv, slip, commission, max_trades, profit_stop,
    out_int, out_balance, by_session,
):
    for a in range(len(first_bars)):
        out_balance[a] = _attempt(
            o, h, l, c, label, phantom, next_label_i, flat_before, flat_end, entry_refused, decision_blocked, session,
            sig_bar, sig_side, sig_contracts, sig_sl, sig_tp, sig_cap, sig_floor,
            first_bars[a], end_bars[a],
            start_balance, profit_target, mll_offset, freeze_trigger, freeze_floor, dll, consistency,
            pv, slip, commission, max_trades, profit_stop,
            out_int[a], by_session,
        )


FIELDS = ("status", "end_bar", "n_days", "n_entries", "n_sl", "n_tp", "n_lock", "n_mll", "n_close", "n_rejected",
          "events", "n_cap", "n_floor", "n_long")


def simulate(
    market: Market, run: SignalArrays, terms: Terms, first_bars: np.ndarray, end_bars: np.ndarray,
) -> Dict[str, np.ndarray]:
    """One run (config, seed) over many attempts. Returns one array per field in FIELDS, the `balance`, and the
    entries `by_session` summed over the attempts."""
    out_int = np.zeros((len(first_bars), len(FIELDS)), dtype=np.int64)
    out_balance = np.zeros(len(first_bars), dtype=np.float64)
    by_session = np.zeros(4, dtype=np.int64)
    _attempts(
        market.open, market.high, market.low, market.close, market.label, market.phantom, market.next_label_i,
        market.flat_before, market.flat_end, market.entry_refused, market.decision_blocked, market.session,
        run.bar_i, run.side, run.contracts, run.sl_points, run.tp_points, run.cap_binds, run.floor_overshoots,
        first_bars.astype(np.int64), end_bars.astype(np.int64),
        terms.start_balance, terms.profit_target, terms.mll_offset, terms.freeze_trigger, terms.freeze_floor,
        terms.daily_loss_limit, terms.consistency, terms.point_value, terms.slip_points, terms.commission,
        terms.max_trades, terms.profit_stop, out_int, out_balance, by_session,
    )
    result = {name: out_int[:, j] for j, name in enumerate(FIELDS)}
    result["balance"] = out_balance
    result["by_session"] = by_session
    return result
