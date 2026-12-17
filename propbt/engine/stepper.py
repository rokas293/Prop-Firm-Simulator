"""The per-bar engine loop, as an object you can drive one bar (or one batch)
at a time. `run_backtest` is "tag the bars, then step until done"; Autopilot
(FXR_V2_SPEC.md section 8) feeds the same stepper the 1-minute bars a replay
session has revealed so far. One implementation of the loop is what makes an
Autopilot run and the offline backtest the same computation, not two that
have to be kept in agreement.

No-look-ahead, structurally (unchanged from the loop this was extracted from).
For each real bar t, in increasing timestamp order:
  1. broker.process_bar(t) resolves fills for orders/positions decided on
     STRICTLY earlier bars, using only bar t's own OHLC (this is what makes
     a decision made at bar t-1 execute "at bar t", i.e. that order's t+1).
  2. Portfolio marks to market as of bar t's close -> balance & equity.
  3. PropRulesTracker.on_bar consumes that balance/equity (MLL breach,
     daily loss lock, target/consistency).
  4. Only THEN does the strategy see bar t (via `history = frame[:i+1]`, a
     slice that cannot physically contain bar t+1 or later) and return
     orders, which are submitted for the NEXT bar's process_bar call.

Steps 1-3 for bar t never depend on anything the strategy decides at step 4
for bar t, and step 4 never sees data past bar t's own close. The stepper can
only ever see bars that were `append`ed to it, so a caller that appends bars
up to a cursor cannot leak anything beyond it.

Nothing in here changes fills, PnL or prop-rule decisions: `equity_log` only
RECORDS per-bar bookkeeping that already exists in `status`/`prop_rules`.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from dataclasses import dataclass, field
from typing import AbstractSet, Dict, List, Mapping, Optional, Sequence

import pandas as pd

from propbt.config import ContractSpec, PropRulesConfig, SessionsConfig
from propbt.data.rolls import RollSchedule, RollSwitch
from propbt.data.sessions import tag_sessions
from propbt.engine.broker import Broker, Rejection
from propbt.engine.convention import V3, EngineConvention
from propbt.engine.decisions import DecisionLog
from propbt.engine.events import Bar, Fill, FillType, Order, OrderType
from propbt.engine.overlay import AccountOverlay
from propbt.engine.portfolio import Portfolio
from propbt.engine.prop_rules import BarRuleStatus, CombineResult, PropRulesTracker
from propbt.engine.restrictions import next_close_after, restrictions_for
from propbt.strategy.base import BarState, Strategy

_ONE_BAR = pd.Timedelta(minutes=1)
REASON_EXCLUDED_DAY = "excluded_day"


@dataclass(frozen=True)
class EquityLogRow:
    """Per-bar prop-rule bookkeeping, for the run-bundle/viz layer only --
    nothing here is read back by the engine. `daily_loss_floor` and
    `target_level` aren't stored (they're trivial derivations from
    day_start_balance/PropRulesConfig); the bundle writer computes them."""
    ts: pd.Timestamp
    balance: float
    equity: float
    mll_floor: float
    trading_day: dt.date
    day_start_balance: float
    breached: bool         # True only on the exact bar a newly_failed MLL breach occurred
    daily_locked: bool
    # The worst equity the account touched in the bar (convention v2 only; None = v1 saw the close).
    equity_low: Optional[float] = None


@dataclass(frozen=True)
class BarOutcome:
    """What one processed bar did. `fills` are everything the broker booked at
    this bar (entries, SL/TP exits, forced flattens); `orders` are what the
    strategy decided on this bar's close, to execute from the next bar on."""
    bar: Bar
    fills: List[Fill]
    status: BarRuleStatus
    balance: float
    equity: float
    orders: List[Order]
    strategy_called: bool      # False while daily-locked or when no strategy is attached
    finished: Optional[str]    # None | "failed" | "passed": the run ends at this bar


class EngineStepper:
    """Drives broker + portfolio + prop-rule tracker + strategy bar by bar.

    `strategy` may be None (positions are still managed and the account still
    marked, but nothing new is decided) and may be replaced between bars with
    `set_strategy`. `trading_start_ts`, if given, lets the frame hold bars
    BEFORE trading starts (warm-up context for fair value / consolidation /
    swings): those bars are skipped entirely -- no fills, no prop-rule
    tracking, no strategy calls -- but still count as `history` once trading
    does start, since that is legitimate already-happened market data.
    """

    def __init__(
        self,
        symbol: str,
        contracts: Dict[str, ContractSpec],
        prop_rules_config: PropRulesConfig,
        sessions_config: SessionsConfig,
        slippage_ticks: int = 1,
        strategy: Optional[Strategy] = None,
        trading_start_ts: Optional[pd.Timestamp] = None,
        decisions: Optional[DecisionLog] = None,
        news_events: Optional[Sequence[pd.Timestamp]] = None,
        overlay: Optional[AccountOverlay] = None,
        prop_rules: Optional[PropRulesTracker] = None,
        convention: EngineConvention = V3,
        roll_schedule: Optional[RollSchedule] = None,
        excluded_days: AbstractSet[dt.date] = frozenset(),
        cash_events: Optional[Mapping[int, Sequence[float]]] = None,
    ):
        self.symbol = symbol
        self.convention = convention
        self.contracts = contracts
        # A recorder only: it is told what each processed bar did and decides nothing.
        self.decisions = decisions
        self.sessions_config = sessions_config
        self.strategy = strategy
        self.trading_start_ts = trading_start_ts

        # No-overnight / no-weekend / no-news, only when the rule set enables them (all off
        # for every config the offline research uses, so the loop below is unchanged).
        self.restrictions = restrictions_for(prop_rules_config, news_events)
        self._holding = self.restrictions.holding
        self._next_close: Optional[pd.Timestamp] = None   # the close the position must be flat by
        self._close_ready = False
        self._prev_bar: Optional[Bar] = None
        # Data version 2 only (None = every run on version 1): the contract switches nothing is held across.
        self.roll_schedule = roll_schedule
        self._roll: Optional[RollSwitch] = None
        self._roll_ready = False
        # Trading days on which no position is opened (data-quality exclusions, propbt/data/quality.py).
        self.excluded_days = excluded_days
        # Realised amounts that are not fills, by the bar (UTC ns) they are credited at: credited to the balance
        # before the bar's own start balance is read, so the bar's worst point is judged from the new balance.
        # None = none, which is every run but an Eval Lab import with trades priced from the export.
        self.cash_events = cash_events

        self.broker = Broker(
            contracts=contracts,
            slippage_ticks=slippage_ticks,
            commissions=prop_rules_config.commissions,
            max_open_contracts=prop_rules_config.max_open_contracts,
            restrictions=self.restrictions if self.restrictions.any else None,
            # R2 (convention 3): the cap weighs a micro at the rule set's micro_weight. Before it,
            # every contract counted 1, whatever the rule set says, so a v1/v2 run is unchanged.
            micro_weight=prop_rules_config.micro_weight if convention.mini_equivalent_cap else 1.0,
        )
        self.portfolio = Portfolio(contracts=contracts, start_balance=prop_rules_config.start_balance)
        # `prop_rules` lets a caller hand in a tracker that already holds history (Autopilot seeds it
        # with the account's manual days before the bot is switched on); None = a fresh one.
        self.prop_rules = prop_rules if prop_rules is not None else PropRulesTracker(prop_rules_config)
        self.equity_log: List[EquityLogRow] = []

        # G10c: the rest of the account. With an overlay the tracker judges the WHOLE account (this
        # book plus the overlay's) and the broker counts the overlay's contracts against the cap.
        # `account_log` is every observation the tracker was given, in order, as
        # (ts, trading_day, balance, equity, is_bar_row): the verdict is a replay of it. Without an
        # overlay none of this is touched and `account_log` stays empty.
        self.overlay = overlay
        self.account_log: List[tuple] = []
        self._last_day: Optional[dt.date] = None
        self._applied_realized = 0.0
        self._last_bot_float = 0.0
        if overlay is not None:
            self.broker.external_contracts = lambda ts: overlay.view(ts).contracts

        self.frame: Optional[pd.DataFrame] = None   # tagged bars (warm-up + everything appended)
        self._i = 0                                  # next frame index to consume
        self.finished: Optional[str] = None          # None | "failed" | "passed"

    # ---- feeding -----------------------------------------------------------

    def append(self, bars: pd.DataFrame) -> None:
        """Add raw 1-minute bars (loader schema). They must come strictly after
        everything already held. Tagging is per-row wall-clock arithmetic, so
        tagging a chunk alone equals tagging it as part of the whole."""
        tagged = tag_sessions(bars, self.sessions_config)
        if self.frame is None:
            self.frame = tagged
        elif len(tagged):
            if len(self.frame) and tagged.index[0] <= self.frame.index[-1]:
                raise ValueError("appended bars must come strictly after the bars already held")
            self.frame = pd.concat([self.frame, tagged])
        if self.trading_start_ts is not None:
            start_i = self.frame.index.searchsorted(self.trading_start_ts, side="left")
            self._i = max(self._i, int(start_i))

    @property
    def n_held(self) -> int:
        return 0 if self.frame is None else len(self.frame)

    @property
    def n_pending(self) -> int:
        """Held bars not yet consumed (halt bars included)."""
        return max(0, self.n_held - self._i)

    @property
    def last_held_ts(self) -> Optional[pd.Timestamp]:
        return None if not self.n_held else self.frame.index[-1]

    def set_strategy(self, strategy: Optional[Strategy]) -> None:
        self.strategy = strategy

    # ---- stepping ----------------------------------------------------------

    def step(self) -> Optional[BarOutcome]:
        """Consume held bars until one real trading bar is processed and
        return what it did; None when nothing is left (or the run finished)."""
        if self.finished is not None:
            return None
        frame = self.frame
        n = self.n_held
        while self._i < n:
            i = self._i
            self._i += 1
            row = frame.iloc[i]
            trading_day = row["trading_day"]
            if trading_day is None:
                continue  # maintenance-halt bar -- not a real trading bar
            outcome = self._process(i, row, trading_day)
            self._prev_bar = outcome.bar
            if self.decisions is not None:
                self.decisions.observe(outcome, self.broker.rejections)
            return outcome
        return None

    def run(self) -> int:
        """Step through every held bar (or until the run finishes). Returns
        how many real bars were processed."""
        count = 0
        while self.step() is not None:
            count += 1
        return count

    def _process(self, i: int, row: pd.Series, trading_day: dt.date) -> BarOutcome:
        symbol, broker, portfolio, prop_rules = self.symbol, self.broker, self.portfolio, self.prop_rules
        ts = self.frame.index[i]
        bar = Bar(
            symbol=symbol, ts=ts, open=row["open"], high=row["high"],
            low=row["low"], close=row["close"], volume=int(row["volume"]),
            trading_day=trading_day, session=row["session"],
        )
        bar_fills: List[Fill] = []

        # (account overlay only) the previous trading day's last exits are credited to that day:
        # decided now, from the book as it stood BEFORE this bar's fills.
        catch_up = self._catch_up_needed(trading_day, ts) if self.overlay is not None else None

        # 0. (no-overnight / no-weekend only) a close that fell in a gap before this bar:
        # the position was last priced at the bar before it, and nothing fills on this one.
        holding = self._holding
        if holding is not None:
            if not self._close_ready:
                self._next_close = next_close_after(holding, ts)
                self._close_ready = True
            while self._next_close is not None and ts >= self._next_close:
                if self._prev_bar is not None:
                    for f in broker.flatten(self._prev_bar, FillType.SESSION_CLOSE_FLATTEN):
                        portfolio.apply_fill(f)
                        bar_fills.append(f)
                self._next_close = next_close_after(holding, self._next_close)

        # 0b. (data version 2 only) this bar is on the new contract: anything still held was last priced on
        # the old one, and a working order's levels are the old contract's prices.
        schedule = self.roll_schedule
        if schedule is not None:
            if not self._roll_ready:
                self._roll = schedule.next_after(ts)
                self._roll_ready = True
            while self._roll is not None and ts >= self._roll.open_at:
                if self._prev_bar is not None:
                    for f in broker.flatten(self._prev_bar, FillType.CLOSED_FOR_ROLL):
                        portfolio.apply_fill(f)
                        bar_fills.append(f)
                broker.cancel_pending(symbol)
                self._roll = schedule.next_after(self._roll.open_at)

        # 0c. an excluded day: an order decided on an earlier day must not fill on it
        excluded = trading_day in self.excluded_days
        if excluded:
            for order in broker.cancel_pending(symbol):
                if order.order_type is OrderType.CLOSE:   # closing is never refused
                    broker.submit_order(order)
                else:
                    broker.rejections.append(Rejection(ts, symbol, order.ts, REASON_EXCLUDED_DAY))

        if self.cash_events is not None:
            for amount in self.cash_events.get(ts.value, ()):
                portfolio.credit(amount)

        # 1. fills for decisions made on earlier bars, using only bar i's OHLC
        worst_point = self.convention.worst_point
        start_positions = dict(broker.open_positions) if worst_point else None
        balance_start = portfolio.balance
        step1_fills: List[Fill] = []
        for f in broker.process_bar(bar):
            portfolio.apply_fill(f)
            bar_fills.append(f)
            step1_fills.append(f)

        # 2. mark to market as of this bar's close
        balance = portfolio.balance
        equity = portfolio.mark_to_market(bar.ts, {symbol: bar.close}, broker.open_positions)

        # 3. prop rules (convention v2: judged at the bar's worst point, not its close)
        worst: Optional[float] = None
        best: Optional[float] = None
        if worst_point:
            worst, best = self._bar_extremes(bar, start_positions, balance_start, step1_fills, equity)
        if self.overlay is None:
            if worst_point:
                status = self._observe_bar(bar, trading_day, balance, equity, worst, best)
            else:
                status = prop_rules.on_bar(bar.ts, bar.trading_day, balance, equity)
        else:
            status = self._observe_account(bar, trading_day, balance, equity, catch_up, worst, best)

        self.equity_log.append(EquityLogRow(
            ts=bar.ts, balance=balance, equity=equity, mll_floor=status.mll_floor,
            trading_day=trading_day, day_start_balance=prop_rules.day_start_balance,
            breached=status.newly_failed, daily_locked=status.is_daily_locked,
            equity_low=worst,
        ))

        if status.newly_failed:
            for f in broker.flatten(
                bar, FillType.MLL_BREACH_FLATTEN,
                price=self._crossing_flatten_price(bar, balance, prop_rules.mll_floor),
            ):
                portfolio.apply_fill(f)
                bar_fills.append(f)
            self.finished = "failed"
            return BarOutcome(bar, bar_fills, status, balance, equity, [], False, self.finished)

        if status.newly_daily_locked:
            for f in broker.flatten(
                bar, FillType.DAILY_LOCK_FLATTEN,
                price=self._crossing_flatten_price(
                    bar, balance, prop_rules.day_start_balance - (prop_rules.config.daily_loss_limit or 0.0),
                ),
            ):
                portfolio.apply_fill(f)
                bar_fills.append(f)

        if status.newly_passed:
            self.finished = "passed"
            return BarOutcome(bar, bar_fills, status, balance, equity, [], False, self.finished)

        # 3a. CLOSE orders: at this bar's close, after its stop, target and prop rules.
        for f in broker.close_at_market(bar):
            portfolio.apply_fill(f)
            bar_fills.append(f)

        # 3b. (no-overnight / no-weekend only) the close lands at this bar's end: flat at its close.
        if holding is not None:
            end = ts + _ONE_BAR
            while self._next_close is not None and end >= self._next_close:
                for f in broker.flatten(bar, FillType.SESSION_CLOSE_FLATTEN):
                    portfolio.apply_fill(f)
                    bar_fills.append(f)
                self._next_close = next_close_after(holding, self._next_close)

        # 3c. (data version 2 only) the last session on the old contract ends with this bar: flat at its close.
        if self._roll is not None and ts + _ONE_BAR >= self._roll.close_at:
            for f in broker.flatten(bar, FillType.CLOSED_FOR_ROLL):
                portfolio.apply_fill(f)
                bar_fills.append(f)

        # 4. strategy sees bar i (and everything before it) only
        orders: List[Order] = []
        called = False
        if self.strategy is not None and not status.is_daily_locked:
            called = True
            state = BarState(
                symbol=symbol, i=i, bar=bar, history=self.frame.iloc[: i + 1],
                open_positions=dict(broker.open_positions),
                balance=portfolio.balance, equity=equity,
                daily_locked=status.is_daily_locked, trading_day=trading_day,
            )
            orders = list(self.strategy.on_bar(state))
            for order in orders:
                if excluded and order.order_type is not OrderType.CLOSE:
                    broker.rejections.append(Rejection(ts, symbol, order.ts, REASON_EXCLUDED_DAY))
                else:
                    broker.submit_order(order)

        return BarOutcome(bar, bar_fills, status, balance, equity, orders, called, None)

    # ---- R1: the worst point of a bar (convention v2) --------------------------

    def _bar_extremes(self, bar: Bar, start_positions, balance_start: float, step1_fills: List[Fill],
                      close_equity: float):
        """(worst, best) equity this book touched inside `bar`, from that bar's own OHLC only.

        One position per symbol, so a bar holds at most two exposures one after the other: the
        position open when the bar began (until its SL/TP fill, if any), then a position entered
        in the bar. Per exposure the worst point is its float at the bar's adverse extreme (a
        long's low, a short's high), except: a stop-loss exit's worst point IS the stop fill (the
        position ends there), and a take-profit exit's is the lesser of the adverse extreme and
        the profit itself. A position entered in the bar is exposed to the bar's whole extreme
        (a stop/limit entry: a bound, not a path -- the extreme may precede the fill).
        Commission is charged at exit, so a flat book's worst == its balance == its close.
        """
        pv = self.contracts[self.symbol].point_value
        start = start_positions.get(self.symbol)
        exit_types = (FillType.STOP_LOSS, FillType.TAKE_PROFIT)
        fills = list(step1_fills)

        def exposure(side, contracts, entry_price, exit_fill):
            sign = side.sign
            adv, fav = (bar.low, bar.high) if sign == 1 else (bar.high, bar.low)
            f_adv = sign * (adv - entry_price) * pv * contracts
            f_fav = sign * (fav - entry_price) * pv * contracts
            if exit_fill is None:
                f_close = sign * (bar.close - entry_price) * pv * contracts
                return min(f_adv, f_close), max(f_fav, f_close)
            realized = float(exit_fill.realized_pnl)
            if exit_fill.fill_type is FillType.STOP_LOSS:
                return realized, max(f_fav, realized)
            return min(f_adv, realized), realized

        worst = best = close_equity
        balance_now = balance_start
        if start is not None:
            ex = fills.pop(0) if fills and fills[0].fill_type in exit_types else None
            w, b = exposure(start.side, start.contracts, start.entry_price, ex)
            worst = min(worst, balance_start + w)
            best = max(best, balance_start + b)
            if ex is not None:
                balance_now = balance_start + float(ex.realized_pnl) - ex.commission
        if fills and fills[0].fill_type is FillType.ENTRY:
            en = fills.pop(0)
            ex = fills.pop(0) if fills and fills[0].fill_type in exit_types else None
            w, b = exposure(en.side, en.contracts, en.price, ex)
            worst = min(worst, balance_now + w)
            best = max(best, balance_now + b)
        return worst, best

    def _observe_bar(self, bar: Bar, trading_day: dt.date, balance: float, equity: float,
                     worst: float, best: float):
        """No-overlay v2 observation: a trailing floor sees the favourable extreme first (the
        stricter order, as the journal replay does), then the account is judged at the worst point."""
        prop_rules = self.prop_rules
        failed = locked = passed = False
        status = None

        def feed(eq):
            nonlocal failed, locked, passed, status
            status = prop_rules.on_bar(bar.ts, trading_day, balance, eq)
            failed = failed or status.newly_failed
            locked = locked or status.newly_daily_locked
            passed = passed or status.newly_passed

        if prop_rules.config.mll_type == "intraday_trailing" and best > equity:
            feed(best)
        feed(worst)
        return dataclasses.replace(status, newly_failed=failed, newly_daily_locked=locked, newly_passed=passed)

    def _crossing_flatten_price(self, bar: Bar, balance: float, threshold_equity: float) -> Optional[float]:
        """v2 forced flatten: the WORSE of the bar's close and the price at which the account's
        equity crossed `threshold_equity` (a long's lower, a short's higher). None = fill at the
        close as before: v1, no single open position to price, or other exposure on the account
        (an overlay), where no single crossing price exists -- a recorded limitation (close +
        slippage is used there)."""
        if not self.convention.flatten_worse_of:
            return None
        pos = self.broker.open_positions.get(self.symbol)
        if pos is None or len(self.broker.open_positions) != 1:
            return None
        extra = 0.0
        if self.overlay is not None:
            view = self.overlay.view(bar.ts)
            if view.contracts or view.open_pnl or view.open_pnl_best:
                return None
            extra = view.realized
        pv = self.contracts[self.symbol].point_value
        sign = pos.side.sign
        crossing = pos.entry_price + (threshold_equity - (balance + extra)) / (sign * pv * pos.contracts)
        if pos.entry_ts < bar.ts:   # open before the bar: if it opened beyond the level, it crossed at the open
            crossing = min(crossing, bar.open) if sign == 1 else max(crossing, bar.open)
        return min(bar.close, crossing) if sign == 1 else max(bar.close, crossing)

    # ---- the account overlay (G10c) ------------------------------------------

    def _catch_up_needed(self, trading_day: dt.date, ts: pd.Timestamp):
        """None, or (previous day, realized, bot balance, bot float): a manual exit stamped on the
        last bar of a trading day becomes visible one bar later (rule A1), which is on the NEXT
        trading day; it must be credited to the day it happened, so the tracker is told once
        more about the old day before it rolls over."""
        if self._last_day is None or trading_day == self._last_day:
            return None
        view = self.overlay.view(ts)
        if view.realized == self._applied_realized:
            return None
        return (self._last_day, view.realized, self.portfolio.balance, self._last_bot_float)

    def _observe_account(
        self, bar: Bar, trading_day: dt.date, balance: float, equity: float, catch_up,
        worst: Optional[float] = None, best: Optional[float] = None,
    ):
        """Feed the tracker this bar as ONE account: this book plus the overlay's. Several
        observations may be needed for one bar (the day catch-up, a favourable extreme first for an
        intraday-trailing floor, then the bar's own); the aggregate of their events is the bar's."""
        prop_rules = self.prop_rules
        view = self.overlay.view(bar.ts)
        newly_failed = newly_locked = newly_passed = False
        status = None

        def feed(ts, day, bal, eq, bar_row, curve_eq=None):
            nonlocal newly_failed, newly_locked, newly_passed, status
            status = prop_rules.on_bar(ts, day, bal, eq)
            # convention 2: a bar row also carries the equity the CURVE shows (the book at its close, the
            # other book at its extreme -- what v1 observed), because `eq` is the worst point the rules saw.
            self.account_log.append((ts, day, bal, eq, bar_row) if curve_eq is None else (ts, day, bal, eq, bar_row, curve_eq))
            newly_failed = newly_failed or status.newly_failed
            newly_locked = newly_locked or status.newly_daily_locked
            newly_passed = newly_passed or status.newly_passed

        if catch_up is not None:
            day, realized, bot_balance, bot_float = catch_up
            bal = bot_balance + realized
            feed(bar.ts, day, bal, bal + bot_float, False)

        acct_balance = balance + view.realized
        bot_worst = equity if worst is None else worst      # v1: the close
        bot_best = equity if best is None else best
        if prop_rules.config.mll_type == "intraday_trailing" and (view.open_pnl_best > 0 or bot_best > equity):
            feed(bar.ts, bar.trading_day, acct_balance, bot_best + view.realized + view.open_pnl_best, False)
        feed(bar.ts, bar.trading_day, acct_balance, bot_worst + view.realized + view.open_pnl, True,
             None if worst is None else equity + view.realized + view.open_pnl)

        self._last_day = trading_day
        self._applied_realized = view.realized
        self._last_bot_float = equity - balance
        return dataclasses.replace(
            status, newly_failed=newly_failed, newly_daily_locked=newly_locked, newly_passed=newly_passed,
        )

    # ---- results -----------------------------------------------------------

    @property
    def rejections(self) -> List[Rejection]:
        return self.broker.rejections

    def finalize(self) -> CombineResult:
        """Close the open trading day and return the Combine verdict. This
        MUTATES the tracker (it trails the floor and logs the day): call it
        once, when the run is over -- not mid-stream for a "where do things
        stand" reading."""
        balance = self.portfolio.balance
        if self.overlay is not None:
            balance += self._applied_realized     # the account's, not this book's alone
        return self.prop_rules.finalize(final_balance=balance)
