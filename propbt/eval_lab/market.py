"""One instrument's bars and the engine's per-bar flags, as the simulator reads them. Every flag is a function of
bar timestamps, the calendar and the rule set: none reads a price."""
from __future__ import annotations

import datetime as dt
from collections.abc import Set as AbstractSet

import numpy as np

from propbt.data.rolls import RollSchedule
from propbt.engine.restrictions import HoldingRule
from propbt.eval_lab.sim import Market
from propbt.research.pass_lab.guard import OutOfSampleRefused, in_sample_cut
from propbt.research.pass_lab.signals import holding_flags

_MINUTE_NS = 60_000_000_000
BAR_FIELDS = ("ts_ns", "open", "high", "low", "close", "label", "wall_day", "session")


def roll_flags(ts_ns: np.ndarray, schedule: RollSchedule | None) -> tuple[np.ndarray, np.ndarray]:
    """(roll_before, roll_end), from stepper.py steps 0b and 3c: the new contract opened between the previous bar
    and this one; or this bar ends at or after the old contract's last close and the new one has not opened."""
    n = len(ts_ns)
    before = np.zeros(n, dtype=bool)
    end = np.zeros(n, dtype=bool)
    if schedule is None or not schedule.switches:
        return before, end
    opens = np.array([s.open_at.value for s in schedule.switches], dtype=np.int64)
    closes = np.array([s.close_at.value for s in schedule.switches], dtype=np.int64)
    passed = np.searchsorted(opens, ts_ns, side="right")          # switches whose new contract has opened
    before[1:] = passed[1:] > passed[:-1]
    has_next = passed < len(opens)
    end[has_next] = ts_ns[has_next] + _MINUTE_NS >= closes[passed[has_next]]
    return before, end


def build_market(
    bars: dict[str, np.ndarray], holding: HoldingRule | None, blocks_decisions: bool = False,
    schedule: RollSchedule | None = None, excluded_days: AbstractSet[dt.date] = frozenset(),
) -> Market:
    """`blocks_decisions`: the strategy itself takes no decision that would fill after the close (PassLabPolicy
    does; A1 and an imported list leave it to the broker's refusal)."""
    ts_ns = bars["ts_ns"]
    n = len(ts_ns)
    if n and ts_ns[-1] >= in_sample_cut().value:
        raise OutOfSampleRefused("the bars reach past the in-sample cut")
    if np.any(np.diff(ts_ns) <= 0):
        raise ValueError("bars are out of order")
    if holding is None:
        flags = {name: np.zeros(n, dtype=bool) for name in ("flat_before", "flat_end", "entry_refused", "decision_blocked")}
    else:
        flags = holding_flags(ts_ns, holding)
    label = bars["label"]
    changes = np.flatnonzero(np.diff(label)) + 1
    next_label_i = np.append(changes, n)[np.searchsorted(changes, np.arange(n), side="right")].astype(np.int32)
    roll_before, roll_end = roll_flags(ts_ns, schedule)
    excluded = np.isin(label, np.array([d.toordinal() for d in excluded_days], dtype=label.dtype))
    return Market(
        open=bars["open"], high=bars["high"], low=bars["low"], close=bars["close"], label=label,
        wall_day=bars["wall_day"], next_label_i=next_label_i, flat_before=flags["flat_before"],
        flat_end=flags["flat_end"], entry_refused=flags["entry_refused"],
        decision_blocked=flags["decision_blocked"] if blocks_decisions else np.zeros(n, dtype=bool),
        roll_before=roll_before, roll_end=roll_end, excluded=excluded, session=bars["session"], ts_ns=ts_ns,
    )
