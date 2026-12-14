"""Typed events that flow through the engine: Bar (market data) -> Signal /
Order (strategy intent) -> Fill (what the broker actually did).
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from enum import Enum
from typing import Optional

import pandas as pd


class Side(str, Enum):
    LONG = "long"
    SHORT = "short"

    @property
    def sign(self) -> int:
        """+1 for LONG, -1 for SHORT -- the direction PnL/slippage move in."""
        return 1 if self is Side.LONG else -1


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    # close the open position of this side, all of it, at the close of the first eligible bar
    CLOSE = "close"


class FillType(str, Enum):
    ENTRY = "entry"
    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    DAILY_LOCK_FLATTEN = "daily_lock_flatten"
    MLL_BREACH_FLATTEN = "mll_breach_flatten"
    # no-overnight / no-weekend: flat at the configured close (propbt/engine/restrictions.py)
    SESSION_CLOSE_FLATTEN = "session_close_flatten"
    # data version 2: no position is carried across a contract switch (propbt/data/rolls.py)
    CLOSED_FOR_ROLL = "closed_for_roll"
    MARKET_CLOSE = "market_close"   # an OrderType.CLOSE order


@dataclass(frozen=True)
class Bar:
    symbol: str
    ts: pd.Timestamp                 # UTC; represents the bar's OPEN time / interval start
    open: float
    high: float
    low: float
    close: float
    volume: int
    trading_day: Optional[dt.date] = None
    session: Optional[str] = None


@dataclass(frozen=True)
class Signal:
    """Directional intent, before sizing/SL-TP is decided."""
    ts: pd.Timestamp
    symbol: str
    side: Side
    reason: str = ""


@dataclass(frozen=True)
class Order:
    ts: pd.Timestamp                 # decision timestamp (bar t) -- eligible to fill starting the NEXT bar
    symbol: str
    side: Side
    order_type: OrderType
    contracts: int
    limit_price: Optional[float] = None   # required for LIMIT/STOP (the limit/stop trigger level)
    sl_points: Optional[float] = None      # static distance from fill price, in points
    tp_points: Optional[float] = None
    reason: str = ""
    # Absolute SL/TP levels, instead of the distances above, for a strategy whose stop and target are
    # prices (the other side of a range) wherever the entry fills.
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    oco_group: Optional[str] = None            # one order of a group fills, the broker cancels the rest
    expire_ts: Optional[pd.Timestamp] = None   # never fills on a bar opening at or after this instant

    def __post_init__(self) -> None:
        if self.contracts <= 0:
            raise ValueError("Order.contracts must be positive")
        if self.order_type in (OrderType.LIMIT, OrderType.STOP) and self.limit_price is None:
            raise ValueError(f"{self.order_type.value} order requires limit_price")
        if self.sl_points is not None and self.sl_points <= 0:
            raise ValueError("Order.sl_points must be positive (a distance)")
        if self.tp_points is not None and self.tp_points <= 0:
            raise ValueError("Order.tp_points must be positive (a distance)")
        if self.sl_price is not None and self.sl_points is not None:
            raise ValueError("give Order.sl_price or Order.sl_points, not both")
        if self.tp_price is not None and self.tp_points is not None:
            raise ValueError("give Order.tp_price or Order.tp_points, not both")
        if self.limit_price is not None:   # a level on the wrong side of the trigger is a typo, not a plan
            if self.sl_price is not None and self.side.sign * (self.limit_price - self.sl_price) <= 0:
                raise ValueError("Order.sl_price must be on the losing side of limit_price")
            if self.tp_price is not None and self.side.sign * (self.tp_price - self.limit_price) <= 0:
                raise ValueError("Order.tp_price must be on the winning side of limit_price")


@dataclass(frozen=True)
class Fill:
    ts: pd.Timestamp
    symbol: str
    side: Side
    contracts: int
    price: float
    fill_type: FillType
    commission: float = 0.0
    realized_pnl: Optional[float] = None      # None for entries; $ (before commission) for exits
    order_ts: Optional[pd.Timestamp] = None    # originating order's decision ts -- None for forced exits
    reason: str = ""                            # propagated from Order.reason on entry fills; used for leg attribution in reporting
    sl_price: Optional[float] = None            # entry fills only: the position's absolute SL/TP levels, for charting
    tp_price: Optional[float] = None
