"""Order fills, position/SL-TP management, slippage, commissions, and the
position limit (a cap in mini-equivalents; a flat count of contracts when `micro_weight` is 1.0).

Fill timing (no-look-ahead, CLAUDE.md section 2): an Order carries the
timestamp of the bar it was decided on (`order.ts`). `process_bar(bar)` only
fills orders with `order.ts < bar.ts` -- i.e. decided on a STRICTLY earlier
bar. This is enforced by the broker itself, not just by caller discipline,
so a market order decided on bar t fills at bar t+1's open (or a limit/stop
order fills within bar t+1 if its range crosses the level), never using bar
t's own close. An order lives for one bar: filled or not, it is gone after it
(a resting order is one the strategy submits again each bar).

Stop entries fill at the trigger, or at the bar's open when the bar opens
beyond it, plus adverse slippage. Orders sharing an `oco_group` are
one-cancels-other: if one bar reaches several, the one whose trigger is nearest
the open fills (a tie goes to the order submitted first) and the rest are
cancelled.

A CLOSE order closes the open position of its side at the close of the first eligible bar (plus adverse
slippage). That is the end of the bar, so it is not filled by `process_bar`: whatever happens inside the bar
(a stop, a target, a daily lock) comes first, and the engine then calls `close_at_market`. With no position of
that side it does nothing, and no entry restriction applies to it. A position can be stopped out on its own entry bar even when that
extreme may have come before the fill: the bar's path is unknown, so the worse
case is assumed. A stop-LOSS the market gaps through still fills at the stop.

Simplification for Phase 1 (no real strategy legs yet): at most one open
position per symbol at a time; a new entry order for a symbol that already
has an open position is rejected, not queued or pyramided.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import pandas as pd

from propbt.config import CAP_EPSILON, ContractSpec, contract_weight
from propbt.engine.events import Bar, Fill, FillType, Order, OrderType, Side
from propbt.engine.restrictions import Restrictions


@dataclass
class Position:
    symbol: str
    side: Side
    contracts: int
    entry_price: float
    entry_ts: pd.Timestamp
    sl_price: Optional[float]
    tp_price: Optional[float]

    def unrealized_pnl(self, current_price: float, point_value: float) -> float:
        return self.side.sign * (current_price - self.entry_price) * point_value * self.contracts


@dataclass
class Rejection:
    ts: pd.Timestamp
    symbol: str
    order_ts: pd.Timestamp
    reason: str


class Broker:
    def __init__(
        self,
        contracts: Dict[str, ContractSpec],
        slippage_ticks: int,
        commissions: Dict[str, float],
        max_open_contracts: Optional[float],   # None = no position cap (a custom rule set may have none)
        restrictions: Optional[Restrictions] = None,
        micro_weight: float = 1.0,   # R2: what a micro counts for against the cap (1.0 = a plain count)
    ):
        self.contracts = contracts
        self.slippage_ticks = slippage_ticks
        self.commissions = commissions
        self.max_open_contracts = max_open_contracts
        self.micro_weight = micro_weight
        # No-overnight / no-news entry refusals; None (the default) = the loop as it always was.
        self.restrictions = restrictions
        # G10c: cap weight the account holds in another book at a bar's open (Autopilot beside a
        # human), already weighed like this book's (the overlay does it). None offline and in a
        # bot-only session, so the cap is judged as it always was.
        self.external_contracts: Optional[Callable[[pd.Timestamp], float]] = None

        self._pending: List[Order] = []
        self.open_positions: Dict[str, Position] = {}
        self.rejections: List[Rejection] = []

    @property
    def total_open_contracts(self) -> int:
        return sum(p.contracts for p in self.open_positions.values())

    def cap_weight(self, symbol: str, contracts: int) -> float:
        """What `contracts` of `symbol` count for against the position cap (mini-equivalents)."""
        return contracts * contract_weight(self.contracts[symbol], self.micro_weight)

    @property
    def open_cap_weight(self) -> float:
        return sum(self.cap_weight(p.symbol, p.contracts) for p in self.open_positions.values())

    def submit_order(self, order: Order) -> None:
        self._pending.append(order)

    @property
    def pending_orders(self) -> List[Order]:
        """Orders decided but not yet filled (a copy): a market order decided on
        bar t waits here until bar t+1's open."""
        return list(self._pending)

    def cancel_pending(self, symbol: Optional[str] = None) -> List[Order]:
        """Drop orders that have not filled yet (all, or one symbol's) and return
        them. An open position and its SL/TP are untouched. Used when a streaming
        consumer stops deciding (Autopilot switched off)."""
        dropped = [o for o in self._pending if symbol is None or o.symbol == symbol]
        self._pending = [o for o in self._pending if not (symbol is None or o.symbol == symbol)]
        return dropped

    def process_bar(self, bar: Bar) -> List[Fill]:
        """Resolve fills using ONLY this bar's own OHLC. Must be called once
        per bar, in bar-timestamp order, for a given symbol.
        """
        fills: List[Fill] = []

        pos = self.open_positions.get(bar.symbol)
        if pos is not None:
            exit_fill = self._check_stop_take(bar, pos)
            if exit_fill is not None:
                fills.append(exit_fill)
                del self.open_positions[bar.symbol]

        still_pending: List[Order] = []
        eligible: List[Order] = []
        for order in self._pending:
            if order.symbol != bar.symbol or order.ts >= bar.ts:
                still_pending.append(order)  # not this symbol, or not yet eligible
            elif order.order_type is OrderType.CLOSE:
                still_pending.append(order)  # for the end of this bar: close_at_market
            elif order.expire_ts is None or bar.ts < order.expire_ts:
                eligible.append(order)

        if any(o.oco_group is not None for o in eligible):
            eligible.sort(key=lambda o: self._distance_from_open(bar, o))   # stable: ties keep submission order
        filled_groups = set()
        for order in eligible:
            if order.oco_group is not None and order.oco_group in filled_groups:
                continue
            new_fills = self._try_fill_entry(bar, order)
            if new_fills and order.oco_group is not None:
                filled_groups.add(order.oco_group)
            fills.extend(new_fills)
        self._pending = [o for o in still_pending if o.oco_group is None or o.oco_group not in filled_groups]

        return fills

    @staticmethod
    def _distance_from_open(bar: Bar, order: Order) -> float:
        """How far price had to travel from this bar's open to reach the order's level (0 = already there)."""
        if order.order_type is OrderType.MARKET:
            return 0.0
        toward = order.side.sign if order.order_type is OrderType.STOP else -order.side.sign
        return max(0.0, toward * (order.limit_price - bar.open))

    def flatten(self, bar: Bar, fill_type: FillType, price: Optional[float] = None) -> List[Fill]:
        """Force-close any open position in `bar.symbol` at this bar's close
        (plus adverse slippage), and cancel any pending orders for it. Used
        for a daily-loss-lock or an MLL breach -- both require flattening
        immediately, not waiting for the position's own SL/TP.

        `price` (R1 convention v2) replaces the bar close as the base price the adverse
        slippage is applied to; None = the close, as it always was.
        """
        fills: List[Fill] = []
        pos = self.open_positions.pop(bar.symbol, None)
        if pos is not None:
            spec = self.contracts[bar.symbol]
            exit_price = self._apply_slippage(
                bar.symbol, -pos.side.sign, bar.close if price is None else price, adverse=True,
            )
            commission = self.commissions.get(bar.symbol, 0.0) * pos.contracts
            realized_pnl = pos.unrealized_pnl(exit_price, spec.point_value)
            fills.append(Fill(
                ts=bar.ts, symbol=bar.symbol, side=pos.side, contracts=pos.contracts,
                price=exit_price, fill_type=fill_type, commission=commission,
                realized_pnl=realized_pnl, order_ts=None,
            ))
        self._pending = [o for o in self._pending if o.symbol != bar.symbol]
        return fills

    def close_at_market(self, bar: Bar) -> List[Fill]:
        """Resolve the CLOSE orders due on `bar`, at its close. Call after everything inside the bar."""
        due = [o for o in self._pending
               if o.order_type is OrderType.CLOSE and o.symbol == bar.symbol and o.ts < bar.ts]
        if not due:
            return []
        self._pending = [o for o in self._pending if o not in due]
        pos = self.open_positions.get(bar.symbol)
        if pos is None or not any(
            o.side is pos.side and (o.expire_ts is None or bar.ts < o.expire_ts) for o in due
        ):
            return []
        return self.flatten(bar, FillType.MARKET_CLOSE)

    def _apply_slippage(self, symbol: str, direction: int, base_price: float, adverse: bool) -> float:
        """direction: +1 if the transaction is a BUY (adverse = higher price),
        -1 if a SELL (adverse = lower price)."""
        if not adverse or self.slippage_ticks == 0:
            return base_price
        spec = self.contracts[symbol]
        return base_price + direction * self.slippage_ticks * spec.tick_size

    def _try_fill_entry(self, bar: Bar, order: Order) -> List[Fill]:
        if self.restrictions is not None and self.restrictions.any:
            # An order lives for exactly one bar here, so refusing it is cancelling it.
            reason = self.restrictions.entry_refusal(bar.ts)
            if reason is not None:
                self.rejections.append(Rejection(bar.ts, bar.symbol, order.ts, reason))
                return []
        if bar.symbol in self.open_positions:
            self.rejections.append(Rejection(bar.ts, bar.symbol, order.ts, "position_already_open"))
            return []
        external = 0 if self.external_contracts is None else self.external_contracts(bar.ts)
        if self.max_open_contracts is not None and (
            self.open_cap_weight + external + self.cap_weight(bar.symbol, order.contracts)
            > self.max_open_contracts + CAP_EPSILON
        ):
            self.rejections.append(Rejection(bar.ts, bar.symbol, order.ts, "position_limit"))
            return []

        if order.order_type is OrderType.MARKET:
            fill_price = self._apply_slippage(bar.symbol, order.side.sign, bar.open, adverse=True)
        elif order.order_type is OrderType.STOP:
            triggered = (
                (order.side is Side.LONG and bar.high >= order.limit_price)
                or (order.side is Side.SHORT and bar.low <= order.limit_price)
            )
            if not triggered:
                return []  # expires unfilled within this bar
            # a bar that opens beyond the trigger never traded at it: the stop fills at the open
            worse = max if order.side is Side.LONG else min
            fill_price = self._apply_slippage(
                bar.symbol, order.side.sign, worse(order.limit_price, bar.open), adverse=True,
            )
        elif order.order_type is OrderType.LIMIT:
            triggered = (
                (order.side is Side.LONG and bar.low <= order.limit_price)
                or (order.side is Side.SHORT and bar.high >= order.limit_price)
            )
            if not triggered:
                return []
            fill_price = order.limit_price  # limit fills get no adverse slippage
        else:
            raise ValueError(f"Unknown order type {order.order_type}")

        sl_price = fill_price - order.side.sign * order.sl_points if order.sl_points is not None else order.sl_price
        tp_price = fill_price + order.side.sign * order.tp_points if order.tp_points is not None else order.tp_price

        entry_fill = Fill(
            ts=bar.ts, symbol=bar.symbol, side=order.side, contracts=order.contracts,
            price=fill_price, fill_type=FillType.ENTRY, commission=0.0,
            realized_pnl=None, order_ts=order.ts, reason=order.reason,
            sl_price=sl_price, tp_price=tp_price,
        )

        position = Position(
            symbol=bar.symbol, side=order.side, contracts=order.contracts,
            entry_price=fill_price, entry_ts=bar.ts, sl_price=sl_price, tp_price=tp_price,
        )
        self.open_positions[bar.symbol] = position

        fills = [entry_fill]
        # a freshly opened position can still be hit by its own SL/TP within
        # the REMAINDER of this same bar -- not look-ahead, since we're only
        # using this bar's own OHLC to resolve it.
        same_bar_exit = self._check_stop_take(bar, position)
        if same_bar_exit is not None:
            fills.append(same_bar_exit)
            del self.open_positions[bar.symbol]
        return fills

    def _check_stop_take(self, bar: Bar, pos: Position) -> Optional[Fill]:
        hit_sl = pos.sl_price is not None and (
            (pos.side is Side.LONG and bar.low <= pos.sl_price)
            or (pos.side is Side.SHORT and bar.high >= pos.sl_price)
        )
        hit_tp = pos.tp_price is not None and (
            (pos.side is Side.LONG and bar.high >= pos.tp_price)
            or (pos.side is Side.SHORT and bar.low <= pos.tp_price)
        )
        if not hit_sl and not hit_tp:
            return None

        spec = self.contracts[bar.symbol]
        if hit_sl:
            # if both are touched in the same bar, we can't know the true
            # intrabar path from OHLC alone -- conservatively assume the
            # worse outcome (the stop).
            exit_price = self._apply_slippage(bar.symbol, -pos.side.sign, pos.sl_price, adverse=True)
            fill_type = FillType.STOP_LOSS
        else:
            exit_price = pos.tp_price  # limit-style, no adverse slippage
            fill_type = FillType.TAKE_PROFIT

        commission = self.commissions.get(bar.symbol, 0.0) * pos.contracts
        realized_pnl = pos.unrealized_pnl(exit_price, spec.point_value)
        return Fill(
            ts=bar.ts, symbol=bar.symbol, side=pos.side, contracts=pos.contracts,
            price=exit_price, fill_type=fill_type, commission=commission,
            realized_pnl=realized_pnl, order_ts=None,
        )
