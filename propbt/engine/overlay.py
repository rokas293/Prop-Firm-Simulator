"""The rest of the account, as the engine's tracker and cap see it (FXR_V2_SPEC.md
section 8, G10c).

The engine knows nothing about sessions or a browser's sim broker. A caller that
runs it alongside another book of positions (Autopilot, with a human trading the
same account) hands the stepper an `AccountOverlay`: one `OverlayView` per bar,
which the stepper ADDS to its own balance / equity before the prop-rule tracker
looks, and counts against the position cap at a fill. With no overlay -- the
offline backtest, and a bot-only session -- none of this code runs and the loop is
byte-for-byte the one the golden reference pins.

The rule the view must obey (so a replay is the same however it was stepped):
`view(ts)` may use only what happened STRICTLY before the bar `ts` (exits stamped
`< ts` are realized; a position entered `< ts` is alive) plus the price action of
bar `ts` itself (an alive position is marked at that bar's adverse extreme). The
caller owns that guarantee; see app/backend/services/account_book.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import pandas as pd


@dataclass(frozen=True)
class OverlayView:
    realized: float = 0.0        # cumulative P&L (net of commission) of the other book's exits before this bar
    open_pnl: float = 0.0        # its open positions marked at this bar's adverse extreme
    open_pnl_best: float = 0.0   # ... at the favourable extreme (read only by an intraday-trailing floor)
    contracts: float = 0.0       # cap weight it holds at this bar's open (counts against the position cap), weighed like the book's own

    @property
    def is_flat(self) -> bool:
        """Nothing to add: the engine then runs exactly the loop it runs without an overlay."""
        return self.realized == 0.0 and self.open_pnl == 0.0 and self.open_pnl_best == 0.0 and self.contracts == 0.0


class AccountOverlay(Protocol):
    def view(self, ts: pd.Timestamp) -> OverlayView: ...
