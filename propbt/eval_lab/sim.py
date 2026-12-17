"""The fast Combine simulator: E2's `pass_lab/fastsim.py` with three things added. It is a second implementation
of engine rules, so nothing it says is trusted without a parity certificate (parity.py).

  * an entry kind per signal: MARKET fills at the next bar's open; STOP fills at a level, or at the open when the
    bar gaps through it, with stop and target measured from the LEVEL (not the fill),
  * a scripted exit: the position is closed at the close of a given bar (the engine's `close` order),
  * data version 2: flat at the last bar before a contract switch, working orders cancelled after it, and no new
    position on an excluded day. Those refusals are not counted in `n_rejected` (parity ignores them on the
    engine side too: a resting stop order is refused once per bar there, which is bookkeeping, not an outcome).

`_attempt` follows EngineStepper._process step by step and keeps the engine's order of floating-point
operations, including where the engine is arguably wrong (stale end-of-day balance after a gap flatten, the
phantom fall-back Sunday), as E2 did. With the new inputs off it is E2's simulator, which is checked by
reproducing E2's published grid digest (regression.py).

The one thing it does differently from the engine is skip bars: while flat, with no order waiting and nothing
the tracker has not seen, a bar changes nothing until the next signal or the next trading day.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numba import njit

from propbt.config import ContractSpec, PropRulesConfig

KIND_MARKET = 0
KIND_STOP = 1
NO_EXIT = np.iinfo(np.int32).max

STATUS_PASSED = 0
STATUS_FAILED = 1
STATUS_INCOMPLETE = 2

# The first eleven bits are E2's (pass_lab/fastsim.py): its grid files hold them, so they cannot move.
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
EV_ROLL_FLATTEN = 2048
EV_GAP_THROUGH_ENTRY = 4096
EV_CASH_EVENT = 8192

EVENT_NAMES = {
    EV_CASH_EVENT: "trade_priced_from_export",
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
    EV_ROLL_FLATTEN: "closed_for_roll",
    EV_GAP_THROUGH_ENTRY: "stop_entry_gapped_through",
}


@dataclass(frozen=True)
class Market:
    """One instrument's bars and the engine's per-bar flags (market.py builds them)."""
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    label: np.ndarray            # the ENGINE's trading day (phantom days included)
    wall_day: np.ndarray         # the real one
    next_label_i: np.ndarray
    flat_before: np.ndarray
    flat_end: np.ndarray
    entry_refused: np.ndarray
    decision_blocked: np.ndarray
    roll_before: np.ndarray
    roll_end: np.ndarray
    excluded: np.ndarray
    session: np.ndarray
    ts_ns: np.ndarray

    @property
    def phantom(self) -> np.ndarray:
        return self.label != self.wall_day


@dataclass(frozen=True)
class SignalArrays:
    """The signals one run can take: at most one per decision bar, already sized and directed."""
    bar_i: np.ndarray            # the bar the order is decided on; it fills on the next one
    side: np.ndarray             # +1 / -1: the side traded
    trigger: np.ndarray          # +1 / -1: the direction price moved to reach the level (STOP only)
    kind: np.ndarray
    level: np.ndarray            # STOP only
    contracts: np.ndarray        # 0 = the risk cannot buy one: skipped and counted
    sl_points: np.ndarray        # inf = no stop
    tp_points: np.ndarray        # inf = no target
    exit_i: np.ndarray           # NO_EXIT, or the bar whose close ends the position
    cap_binds: np.ndarray
    floor_overshoots: np.ndarray
    # Realised amounts that are not fills (a trade priced from an import's own export): credited to the balance at
    # the START of bar `event_bar_i`, in order. Empty for everything else.
    event_bar_i: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    event_usd: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.float64))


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


def make_terms(
    rules: PropRulesConfig, spec: ContractSpec, slippage_ticks: int, max_trades: int, profit_stop: float | None,
) -> Terms:
    """`rules` already carries the config's consistency and daily-loss choices."""
    return Terms(
        start_balance=rules.start_balance, profit_target=rules.profit_target, mll_offset=rules.mll_initial_offset,
        freeze_trigger=rules.mll_freeze_trigger_balance, freeze_floor=rules.mll_freeze_floor,
        daily_loss_limit=-1.0 if rules.daily_loss_limit is None else rules.daily_loss_limit,
        consistency=rules.consistency_max_pct, point_value=spec.point_value,
        slip_points=slippage_ticks * spec.tick_size, commission=rules.commissions[spec.symbol],
        max_trades=max_trades, profit_stop=-1.0 if profit_stop is None else profit_stop,
    )


@njit(cache=True)
def _attempt(
    o, h, l, c, label, phantom, next_label_i, flat_before, flat_end, entry_refused, decision_blocked, session,
    roll_before, roll_end, excluded,
    sig_bar, sig_side, sig_trigger, sig_kind, sig_level, sig_contracts, sig_sl, sig_tp, sig_exit, sig_cap, sig_floor,
    ev_bar, ev_usd,
    first_bar, end_bar,
    start_balance, profit_target, mll_offset, freeze_trigger, freeze_floor, dll, consistency,
    pv, slip, commission, max_trades, profit_stop,
    out_int, by_session,
):
    """One Combine attempt over bars [first_bar, end_bar). Returns the final balance; `out_int` receives the
    values named in FIELDS."""
    realized = 0.0
    # position
    pos_sign = 0
    pos_contracts = 0
    pos_entry = 0.0
    pos_sl = 0.0
    pos_tp = 0.0
    pos_entry_i = -1
    pos_exit_i = NO_EXIT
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
    n_roll = n_exit = n_skipped = 0
    events = 0
    status = STATUS_INCOMPLETE
    end_i = -1

    sig_i = int(np.searchsorted(sig_bar, first_bar))
    n_sig = len(sig_bar)
    ev_i = int(np.searchsorted(ev_bar, first_bar))
    n_ev = len(ev_bar)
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

        # ---- 0b. the new contract has opened since the previous bar: nothing is carried across ----
        if roll_before[i] and prev_i >= 0:
            if pos_sign != 0:
                exit_price = c[prev_i] + (-pos_sign * slip)
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                realized += pnl
                realized -= commission * pos_contracts
                pos_sign = 0
                n_roll += 1
                events |= EV_ROLL_FLATTEN
            pending = -1

        # ---- 0c. an excluded day takes no new position ----
        if excluded[i]:
            pending = -1

        # ---- 0d. realised amounts that are not fills (trades priced from an import's own export) ----
        balance_before = start_balance + realized
        while ev_i < n_ev and ev_bar[ev_i] <= i:
            realized += ev_usd[ev_i]
            ev_i += 1
            events |= EV_CASH_EVENT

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
            if entry_refused[i] or pos_sign != 0:
                n_rejected += 1
            else:
                sign = int(sig_side[s])
                pos_contracts = int(sig_contracts[s])
                if sig_kind[s] == KIND_STOP:
                    level = sig_level[s]
                    if sig_trigger[s] == 1:
                        base = max(level, o[i])
                    else:
                        base = min(level, o[i])
                    if base != level:
                        events |= EV_GAP_THROUGH_ENTRY
                    pos_entry = base + sign * slip
                    pos_sl = level - sign * sig_sl[s]
                    pos_tp = level + sign * sig_tp[s]
                else:
                    pos_entry = o[i] + sign * slip
                    pos_sl = pos_entry - sign * sig_sl[s]
                    pos_tp = pos_entry + sign * sig_tp[s]
                pos_sign = sign
                pos_entry_i = i
                pos_exit_i = sig_exit[s]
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
                if last_balance != balance_before:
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

        # ---- 3a. a scripted exit (the close order): at this bar's close, after its stop, target and rules ----
        if pos_sign != 0 and i >= pos_exit_i:
            exit_price = c[i] + (-pos_sign * slip)
            pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
            realized += pnl
            realized -= commission * pos_contracts
            pos_sign = 0
            n_exit += 1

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

        # ---- 3c. the last session on the old contract ends with this bar ----
        if roll_end[i]:
            if pos_sign != 0:
                exit_price = c[i] + (-pos_sign * slip)
                pnl = pos_sign * (exit_price - pos_entry) * pv * pos_contracts
                realized += pnl
                realized -= commission * pos_contracts
                pos_sign = 0
                n_roll += 1
                events |= EV_ROLL_FLATTEN
            pending = -1

        # ---- 4. the strategy decides (the engine does not call it while locked) ----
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
                    if sig_contracts[sig_i] == 0:
                        n_skipped += 1
                    else:
                        orders_today += 1
                        if not excluded[i]:
                            pending = sig_i

        # ---- next bar: skip ahead when nothing can happen before the next signal or trading day ----
        prev_i = i
        i += 1
        if pos_sign == 0 and pending < 0 and (start_balance + realized) == last_balance and i < end_bar:
            target = next_label_i[prev_i]
            if ev_i < n_ev and ev_bar[ev_i] < target:
                target = max(ev_bar[ev_i], i)       # a credit is a bar that changes the balance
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
    out_int[14] = n_roll
    out_int[15] = n_exit
    out_int[16] = n_skipped
    return final_balance


@njit(cache=True)
def _attempts(
    o, h, l, c, label, phantom, next_label_i, flat_before, flat_end, entry_refused, decision_blocked, session,
    roll_before, roll_end, excluded,
    sig_bar, sig_side, sig_trigger, sig_kind, sig_level, sig_contracts, sig_sl, sig_tp, sig_exit, sig_cap, sig_floor,
    ev_bar, ev_usd,
    first_bars, end_bars,
    start_balance, profit_target, mll_offset, freeze_trigger, freeze_floor, dll, consistency,
    pv, slip, commission, max_trades, profit_stop,
    out_int, out_balance, by_session,
):
    for a in range(len(first_bars)):
        out_balance[a] = _attempt(
            o, h, l, c, label, phantom, next_label_i, flat_before, flat_end, entry_refused, decision_blocked, session,
            roll_before, roll_end, excluded,
            sig_bar, sig_side, sig_trigger, sig_kind, sig_level, sig_contracts, sig_sl, sig_tp, sig_exit, sig_cap,
            sig_floor,
            ev_bar, ev_usd,
            first_bars[a], end_bars[a],
            start_balance, profit_target, mll_offset, freeze_trigger, freeze_floor, dll, consistency,
            pv, slip, commission, max_trades, profit_stop,
            out_int[a], by_session,
        )


FIELDS = ("status", "end_bar", "n_days", "n_entries", "n_sl", "n_tp", "n_lock", "n_mll", "n_close", "n_rejected",
          "events", "n_cap", "n_floor", "n_long", "n_roll", "n_exit", "n_skipped")
FILL_COUNTS = ("n_entries", "n_sl", "n_tp", "n_lock", "n_mll", "n_close", "n_roll", "n_exit")


def simulate(
    market: Market, run: SignalArrays, terms: Terms, first_bars: np.ndarray, end_bars: np.ndarray,
) -> dict[str, np.ndarray]:
    """One run (config, seed) over many attempts. Returns one array per field in FIELDS, the `balance`, and the
    entries `by_session` summed over the attempts."""
    out_int = np.zeros((len(first_bars), len(FIELDS)), dtype=np.int64)
    out_balance = np.zeros(len(first_bars), dtype=np.float64)
    by_session = np.zeros(4, dtype=np.int64)
    _attempts(
        market.open, market.high, market.low, market.close, market.label, market.phantom, market.next_label_i,
        market.flat_before, market.flat_end, market.entry_refused, market.decision_blocked, market.session,
        market.roll_before, market.roll_end, market.excluded,
        run.bar_i, run.side, run.trigger, run.kind, run.level, run.contracts, run.sl_points, run.tp_points,
        run.exit_i, run.cap_binds, run.floor_overshoots,
        run.event_bar_i.astype(np.int64), run.event_usd.astype(np.float64),
        first_bars.astype(np.int64), end_bars.astype(np.int64),
        terms.start_balance, terms.profit_target, terms.mll_offset, terms.freeze_trigger, terms.freeze_floor,
        terms.daily_loss_limit, terms.consistency, terms.point_value, terms.slip_points, terms.commission,
        terms.max_trades, terms.profit_stop, out_int, out_balance, by_session,
    )
    result = {name: out_int[:, j] for j, name in enumerate(FIELDS)}
    result["balance"] = out_balance
    result["by_session"] = by_session
    return result
