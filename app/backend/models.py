"""Pydantic response models -- one per API shape (VIZ_SPEC.md section 6).
All times are UNIX seconds UTC (Lightweight Charts' native format); the
backend converts from the bundle's tz-aware pandas Timestamps here, once,
so nothing downstream has to think about timezones again.
"""
from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from propbt.data import quality, versions


class RunResultModel(BaseModel):
    passed: bool
    fail_reason: Optional[str] = None
    days_to_fail: Optional[int] = None


class RunSummary(BaseModel):
    run_id: str
    created_at: str
    config_name: str
    instrument: str
    base_timeframe: str
    date_from: str
    date_to: str
    is_oos_split_date: Optional[str] = None
    result: RunResultModel
    params_count: int
    # R1: the account-judging convention the run followed (1 = close-marked, no 16:10 holding;
    # 2 = worst-point marking + flat by 16:10). A bundle written before R1 has no key: 1.
    # Numbers from different conventions are not comparable, so every side-by-side view warns.
    engine_convention: int = 1
    # Which bars it was computed on (propbt/data/versions.py, #47). Absent = 1.
    data_version: int = 1


class RunMetaResponse(RunSummary):
    config_hash: str
    # FXR_SPEC.md phase F6: a manual session (or all of an instrument's
    # sessions) is served through the same /api/runs/{id}/... endpoints as a
    # completed automated run, under a "bt:" id (see manual_analytics.py) --
    # these let the frontend tell them apart without parsing the id. Defaults
    # keep every real run bundle's meta response unchanged.
    source: str = "engine"                      # "engine" | "manual"
    prop_ruleset: Optional[str] = None           # manual runs only: e.g. "topstep_50k"
    session_ids: List[str] = Field(default_factory=list)  # manual runs only
    # G7: the instruments the scope's trades are in (a multi-asset session lists
    # both); the analytics instrument filter offers these. Empty for engine runs.
    instruments: List[str] = Field(default_factory=list)
    # G10: Autopilot (FXR_V2_SPEC.md section 8) traded in this scope. `interrupted`
    # when a run was switched off and back on (its parity with the offline backtest
    # only holds for an uninterrupted run), `autopilot_sessions` how many of the
    # scope's sessions ran it, `autopilot_interruptions` the off->on gaps in total.
    autopilot_sessions: int = 0
    autopilot_interrupted: bool = False
    autopilot_interruptions: int = 0
    # R1: every convention present in the scope (a manual scope can span sessions of both).
    # `engine_convention` above is the lowest. More than one entry = the scope mixes them.
    engine_conventions: List[int] = Field(default_factory=list)
    # The same for data versions (#47).
    data_versions: List[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _default_conventions(self) -> "RunMetaResponse":
        if not self.engine_conventions:
            self.engine_conventions = [self.engine_convention]
        if not self.data_versions:
            self.data_versions = [self.data_version]
        return self


class TradeRecord(BaseModel):
    trade_id: int
    entry_time: int
    exit_time: int
    instrument: str
    side: str
    leg: Optional[str] = None
    session: Optional[str] = None
    trading_day: Optional[str] = None
    size_contracts: int
    entry_price: float
    exit_price: float
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    # G8: the stop the position carried when it FILLED. `sl_price` above is
    # the stop at close, which break-even, a trail or an "Add stop loss" later
    # may have moved; only this one says what was risked at entry (the RR
    # simulator's 1R). None on a trade with no stop at entry, on every engine
    # trade, and on manual trades journaled before G8 (not knowable).
    entry_sl_price: Optional[float] = None
    # The target at the fill (same rules as entry_sl_price; tp_price is the target at close).
    entry_tp_price: Optional[float] = None
    sl_points: Optional[float] = None
    tp_points: Optional[float] = None
    rr_planned: Optional[float] = None
    exit_type: str
    pnl_usd: float
    r_multiple: Optional[float] = None
    commission_usd: float
    mae_points: float
    mfe_points: float
    mae_r: Optional[float] = None
    mfe_r: Optional[float] = None
    bars_held: int
    # FXR_SPEC.md section 2 schema-compat: only populated on manual-run
    # trades (see manual_analytics.py); None/absent on every engine run.
    source: Optional[str] = None            # "manual" | "bot"
    # G10: for a bot trade, which Autopilot on-segment of its session decided it (0 = the
    # first, uninterrupted run; 1+ follow an off -> on). None for manual trades.
    bot_segment: Optional[int] = None
    session_id: Optional[str] = None
    # The journal's own trade id inside session_id. Equals trade_id for a
    # single-session scope; a pooled (all-sessions) scope renumbers trade_id
    # to stay unique across sessions, so this is what links back to the journal.
    session_trade_id: Optional[int] = None
    tags: Optional[List[str]] = None
    setup_name: Optional[str] = None
    grade: Optional[str] = None


class EquityPoint(BaseModel):
    time: int
    balance: float
    open_pnl: float
    equity: float
    # None on a manual run that didn't use a prop ruleset (no floors exist).
    mll_floor: Optional[float] = None
    daily_loss_floor: Optional[float] = None
    target_level: Optional[float] = None
    trading_day: Optional[str] = None
    day_start_balance: float
    breached: bool
    daily_locked: bool
    drawdown_usd: float


class GroupStats(BaseModel):
    trades: int
    net_pnl_usd: float
    net_r: Optional[float] = None
    win_rate: Optional[float] = None
    expectancy_usd: Optional[float] = None
    expectancy_r: Optional[float] = None
    profit_factor: Optional[float] = None
    max_drawdown_usd: float = 0.0


class StatsResult(BaseModel):
    status: str
    fail_reason: Optional[str] = None
    target_hit: bool
    consistency_passed: Optional[bool] = None
    final_balance: float
    trading_days: int
    # Manual runs only (F6): how/when the Combine resolved, so the dashboard
    # can say more than PASSED/FAILED. All None for engine runs and while
    # a manual session is still "incomplete".
    resolved_time: Optional[int] = None
    resolved_trade_id: Optional[int] = None
    trades_to_result: Optional[int] = None
    equity_at_result: Optional[float] = None
    mll_floor_at_result: Optional[float] = None
    daily_loss_lock_days: Optional[int] = None


class StatsResponse(BaseModel):
    scope: str
    overall: GroupStats
    by_leg: Dict[str, GroupStats]
    by_session: Dict[str, GroupStats]
    # Manual runs only (F6): breakdowns along the journal's own dimensions.
    by_setup: Dict[str, GroupStats] = Field(default_factory=dict)
    by_tag: Dict[str, GroupStats] = Field(default_factory=dict)
    by_grade: Dict[str, GroupStats] = Field(default_factory=dict)
    # G10: manual vs bot (Autopilot) trades.
    by_source: Dict[str, GroupStats] = Field(default_factory=dict)
    by_backtest_session: Dict[str, GroupStats] = Field(default_factory=dict)
    result: Optional[StatsResult] = None
    # The consistency line the Score tab judges against, in percent: the scope's own session rule
    # when it has one, else the rules config's (prop_rules.yaml). `consistency_rule_off` says the
    # session's rules switched the rule off, so the config's line is only a reference.
    consistency_limit_pct: float
    consistency_rule_off: bool = False


class MonteCarloResponse(BaseModel):
    method: str
    n_trades: int
    n_sims: int
    seed: int
    drawdown_budget_usd: float
    final_pnl_pct: Dict[str, float]
    max_drawdown_pct: Dict[str, float]
    prob_profit: float
    prob_drawdown_breach: float
    actual_final_pnl: float
    actual_max_drawdown: float
    fan: Dict[str, List[float]]
    actual_path: List[float]


class Bar(BaseModel):
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: int


class DailyRiskPoint(BaseModel):
    trading_day: str
    min_distance_to_mll_usd: float
    min_distance_time: int
    breached: bool
    breach_time: Optional[int] = None
    daily_locked: bool
    daily_lock_time: Optional[int] = None
    trades: int


class IndicatorPoint(BaseModel):
    time: int
    value: float


class AiStatusResponse(BaseModel):
    available: bool


class SummarizeResponse(BaseModel):
    summary: str


class SessionWindow(BaseModel):
    trading_day: str
    session: str
    start: int
    end: int
    fair_value: Optional[float] = None
    fair_value_time: Optional[int] = None


# --- FXR_SPEC.md section 2: manual-backtest sessions (F1 shell). "Session"
# here means a saved manual-replay session (BacktestSession), a completely
# different concept from SessionWindow above (an Asia/London/NY trading-
# session window) -- named `BacktestSession...`/routed under /api/bt-
# sessions specifically to avoid colliding with that pre-existing meaning.

class PropRules(BaseModel):
    """FXR_V2_SPEC.md section 4 (G6): a prop-firm session's rule set. The
    dollar amounts are absolute (off the session's starting balance), the same
    levels propbt's PropRulesTracker enforces -- `bt_session_service` /
    `prop_presets.engine_config` turn this into the tracker's own config, so no
    rule is judged anywhere else. Optional rules are None when not part of the
    account."""
    profit_target: float = Field(gt=0)
    # Where the loss floor sits and how it moves (see propbt.engine.prop_rules).
    max_loss_type: Literal["static", "eod_trailing", "intraday_trailing"] = "eod_trailing"
    max_loss: float = Field(gt=0)
    # A trailing floor stops rising once it reaches the starting balance (Topstep's
    # freeze). Ignored for a static floor.
    max_loss_locks_at_start: bool = True
    daily_loss_limit: Optional[float] = Field(None, gt=0)
    # The best single day may be at most this percent of the total profit.
    consistency_pct: Optional[float] = Field(None, gt=0, le=100)
    # The position cap, in mini-equivalents: each open contract weighs `micro_weight` (a micro) or 1.0
    # (anything else) and the weights of ALL instruments sum. 1.0 is the plain "N contracts" a custom
    # rule set means; Topstep's "5 minis or 50 micros" is 5.0 with a micro weighing 0.1 (R2).
    max_contracts: Optional[float] = Field(None, gt=0)
    micro_weight: float = Field(1.0, gt=0, le=1)
    # Restrictions. Overnight/weekend auto-flatten at `close_time` (ET); news
    # trading is stored here and enforced from G7.
    no_overnight: bool = False
    no_weekend: bool = False
    no_news: bool = False
    # G7: with `no_news`, no entry within this many minutes either side of a
    # high-impact scheduled event (news_events.csv).
    news_window_minutes: int = Field(5, ge=1, le=120)
    close_time: str = Field("16:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class SimAccountModel(BaseModel):
    id: str
    starting_balance: float
    balance: float
    currency: str = "USD"
    # Exactly one of these is set (validated in bt_session_service, not
    # here -- keeps this a plain data shape, no cross-field logic in a
    # response model). risk_per_trade_percent is of the CURRENT balance
    # when actually used to size a trade (F2+); nothing in F1 reads it yet.
    risk_per_trade_percent: Optional[float] = None
    risk_per_trade_usd: Optional[float] = None
    commission_per_contract: float
    # FXR_SPEC.md section 2/B, phase F6: optional prop ruleset ("topstep_50k"
    # = propbt/config/prop_rules.yaml). None = a plain practice account.
    # Optional/defaulted so every session.json written before F6 validates.
    prop_ruleset: Optional[str] = None
    # The account's position cap in mini-equivalents (see PropRules.max_contracts), set from the
    # ruleset's position limit (prop_rules.yaml position_limit) when prop_ruleset is set; None =
    # uncapped practice account.
    max_contracts: Optional[float] = None
    # G6: the concrete rules a prop session is judged by. `prop_ruleset` is only
    # the label ("topstep_50k" when they equal that preset on its balance, else
    # "custom"); a session saved before G6 gets the Topstep preset on load.
    prop_rules: Optional[PropRules] = None
    # G6: commission per contract for each instrument of the session. The
    # single-asset replay prices trades with `commission_per_contract` (the
    # primary asset's value) until multi-asset arrives in G7.
    commissions: Dict[str, float] = Field(default_factory=dict)


class CreateSessionRequest(BaseModel):
    # Which bars the session replays, fixed for its life (#47). None = the current default.
    data_version: Optional[Literal[1, 2]] = None
    # FXR_V2_SPEC.md section 4 (G1): `assets` is the session's instrument
    # list (MNQ/MES); `instrument` stays as the single-asset shorthand and,
    # when both are given, must be one of `assets` (it becomes the primary --
    # the chart's symbol until multi-asset replay lands in G7). At least one
    # of the two is required.
    instrument: Optional[str] = None
    assets: Optional[List[str]] = None
    name: Optional[str] = None
    base_timeframe: str
    # FXR_V2_SPEC.md section 5 (G5): the chart's timeframe and the replay's step
    # size are independent. Both default to base_timeframe (what a v1 client
    # sends), so a session made without them behaves as it always did.
    chart_timeframe: Optional[str] = None
    step_size: Optional[str] = None
    # Exactly one of start_time/random_start is used (random_start=True
    # ignores start_time and picks server-side, so the client never sees --
    # let alone influences -- which historical point it lands on).
    start_time: Optional[int] = None
    random_start: bool = False
    starting_balance: float = 50000.0
    risk_per_trade_percent: Optional[float] = 1.0
    risk_per_trade_usd: Optional[float] = None
    # The Quick Buy/Sell quantity box's starting value (persisted per session
    # and editable from the bottom bar) -- replaces v1's default_contracts.
    quick_quantity: int = 1
    # Unix seconds of the last instant the cursor may reach (None = run to the
    # end of the data). Cannot be combined with random_start.
    end_date: Optional[int] = None
    # G6: with random_start, the session runs this many seconds from the start the
    # server picks (the end date is derived, the start stays hidden from the client).
    random_duration_seconds: Optional[int] = None
    commission_per_contract: float = 1.0
    # G6: per instrument; when given, the primary asset's value is the one trades use.
    commissions: Optional[Dict[str, float]] = None
    # "topstep_50k" (the preset, `prop_rules` optional) or "custom" (`prop_rules`
    # required). The server labels the result by comparing against the preset.
    prop_ruleset: Optional[str] = None
    prop_rules: Optional[PropRules] = None
    # FXR_SPEC.md section F, phase F7b: "no rewind past a placed trade".
    discipline_lock: bool = False
    # FXR_V2_SPEC.md section 3.5/4 (G3): the session's strategy rules, shown as
    # tick-boxes in the Place Order dialog. The editor lands in G6; the field
    # exists now so the dialog has something to render.
    checklist: List[str] = Field(default_factory=list)


# --- FXR_SPEC.md section B/3, phase F4: the sim broker's open position and
# working orders, persisted WITH the session so a mid-trade reload restores
# them instead of silently losing the trade (F2/F3's own flagged gap).
# Deliberately no *_index field -- an index into the currently-loaded bars
# array is meaningless across a reload (a fresh fetch window re-indexes
# everything from 0), same reasoning as cursor_time itself: only the TIME
# survives a reload; the frontend re-resolves it back to an index the same
# way it already does for cursor_time (resyncCursorIndex).

class PersistedPosition(BaseModel):
    # G7: which of the session's assets this position is in (None = the primary,
    # which is every position saved before multi-asset). One position per asset.
    instrument: Optional[str] = None
    side: str
    contracts: int
    entry_price: float
    entry_time: int
    risk_usd: Optional[float] = None
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    # G8: the stop at the moment of the fill, never updated afterwards (sl_price
    # moves with break-even / trail / edits). None = it filled with no stop (or
    # a position saved before G8, which cannot say).
    entry_sl_price: Optional[float] = None
    # The target at the fill (same rules as entry_sl_price; tp_price is the target at close).
    entry_tp_price: Optional[float] = None
    # F4 optional toggles -- carried on the position so they survive a
    # reload same as everything else about it.
    auto_breakeven: bool = False
    trailing_points: Optional[float] = None
    # Section 3.4 (G4): where auto break-even triggers -- a multiple of the risk
    # (`breakeven_r`) or a distance in price points (`breakeven_points`, which
    # wins if both are set). Both None = the original +1R rule.
    breakeven_r: Optional[float] = None
    breakeven_points: Optional[float] = None
    # FXR_V2_SPEC.md section 3.6 (G2): the position's journal identity and its
    # size at entry. Every exit of this position (partial or final) is
    # journaled under `trade_key`, so they merge into ONE trade; `contracts`
    # above is only what is still open. Optional so v1 positions still load.
    trade_key: Optional[str] = None
    initial_contracts: Optional[int] = None
    # Section 3.2: ghost SL/TP levels still waiting to be placed (drag to set,
    # or removed) -- persisted so a reload mid-trade restores them as they were.
    ghost_sl: Optional[float] = None
    ghost_tp: Optional[float] = None
    # Section 3.5 (G3): what the Place Order dialog attached to the trade. They
    # ride on the position until its first exit is journaled, then land on the
    # trade (record_trade). `journal_notes` is the open journal entry's draft.
    tags: List[str] = Field(default_factory=list)
    checklist: List[str] = Field(default_factory=list)
    journal_notes: str = ""


class PersistedWorkingOrder(BaseModel):
    id: str
    instrument: Optional[str] = None  # G7: None = the primary asset
    side: str
    order_type: str  # "limit" | "stop"
    price: float
    contracts: int
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    risk_usd: Optional[float] = None
    placed_time: int
    # Section 3.5 (G3): the dialog's per-order choices. They must survive a
    # reload while the order is still working, and pass to the position when it
    # fills. `journal_on_fill` is "Save & Journal": open the journal entry then.
    auto_breakeven: bool = False
    trailing_points: Optional[float] = None
    breakeven_r: Optional[float] = None
    breakeven_points: Optional[float] = None
    tags: List[str] = Field(default_factory=list)
    checklist: List[str] = Field(default_factory=list)
    journal_notes: str = ""
    journal_on_fill: bool = False


class PropStatus(BaseModel):
    """Where a Topstep session's Combine stands (propbt's PropRulesTracker,
    via manual_analytics.prop_status): passed | failed | incomplete."""
    status: str
    fail_reason: Optional[str] = None
    resolved_trade_id: Optional[int] = None
    trades_to_result: Optional[int] = None


class ScalperConfig(BaseModel):
    """FXR_V2_SPEC.md section 3.4 (G4): Scalper Mode's preset brackets and
    whether it is armed, persisted PER SESSION. Every value is a DISTANCE, never
    a price. The same rules the frontend applies (chart/scalper.ts): values are
    positive; break-even moves the stop, so it is off without one."""
    armed: bool = False
    sl_on: bool = True
    sl_value: float = Field(40, gt=0)
    sl_unit: Literal["ticks", "percent", "usd"] = "ticks"
    tp_on: bool = True
    tp_value: float = Field(2, gt=0)
    # "r" is a multiple of the stop distance; with no stop it places no target.
    tp_unit: Literal["ticks", "percent", "r"] = "r"
    be_on: bool = False
    be_mode: Literal["r", "ticks"] = "r"
    be_value: float = Field(1, gt=0)

    @model_validator(mode="after")
    def _break_even_needs_a_stop(self) -> "ScalperConfig":
        if self.be_on and not self.sl_on:
            self.be_on = False
        return self


# --- FXR_V2_SPEC.md section 8 (G10): Autopilot. The propbt strategy trades the replay on
# the SAME account, stepped by the real engine on the server (propbt.engine.stepper);
# the browser only renders what is stored here and in the journal.

class AutopilotConfigInfo(BaseModel):
    """A strategy config Autopilot could run (propbt/config/*.yaml with `legs`)."""
    id: str
    label: str
    symbol: str
    legs: List[str]                          # the leg(s) the config enables, e.g. ["continuation", "mean_reversion"]
    summary: List[str] = Field(default_factory=list)   # one human line per enabled leg
    supported: bool
    reason: Optional[str] = None             # why it cannot start, when supported is False


class AutopilotSegment(BaseModel):
    """One stretch with the bot deciding, in cursor time (unix seconds)."""
    on_time: int
    off_time: Optional[int] = None


class AutopilotPosition(BaseModel):
    instrument: str
    side: str
    contracts: int
    entry_price: float
    entry_time: int
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    leg: Optional[str] = None
    unrealized_usd: float = 0.0              # at the cursor bar's close, the engine's own mark


class AutopilotPending(BaseModel):
    """A decision that fills at the NEXT bar's open (the engine's t -> t+1 convention)."""
    instrument: str
    side: str
    contracts: int
    decided_time: int
    reason: str = ""
    sl_points: Optional[float] = None
    tp_points: Optional[float] = None


class AutopilotState(BaseModel):
    enabled: bool
    config_id: str
    config_label: str
    config_hash: str
    symbol: str
    legs: List[str] = Field(default_factory=list)
    # running | off | failed | passed | error. `failed`/`passed`: the engine's own tracker
    # resolved the account (the run ends there); `error`: the stored run could not be
    # rebuilt to exactly what was journaled, so it stopped rather than diverge.
    status: str = "running"
    status_detail: Optional[str] = None
    daily_locked: bool = False
    # Off -> on again leaves the engine's strategy state (what it has already traded this
    # session open, ...) fresh while the account carries on, so the run no longer equals
    # an offline backtest: flagged here, in the journal and in analytics.
    interrupted: bool = False
    segments: List[AutopilotSegment] = Field(default_factory=list)
    trading_start: int                      # first bar the bot could decide on (the activation cursor)
    processed_to: int                       # last bar the engine has consumed (<= the session cursor)
    bot_balance: float                      # the engine portfolio's own balance (bot trades only)
    position: Optional[AutopilotPosition] = None
    pending: List[AutopilotPending] = Field(default_factory=list)
    trades: int = 0
    rejections: int = 0
    slippage_ticks: int = 1
    commission_per_contract: float = 0.0
    # G10b: how many decision records the run has written, by kind. The browser compares
    # this across two saves to know a step produced a decision (pause on decision).
    decisions: Dict[str, int] = Field(default_factory=lambda: {"entry": 0, "skip": 0, "exit": 0})
    # G10c: 2 = the bot's tracker and position cap judge the WHOLE account (its own book plus the
    # manual one); 1 = a run from before that, which keeps its own-book gating and its verdict walk.
    coupling: int = 1
    # R1: 2 = the engine judges the account at each bar's worst point and fills a forced flatten at
    # the worse of close and crossing price; 1 = a run from before, rebuilt under the close-marked
    # convention it was journaled with (so its trades never change under it).
    convention: int = 1
    # Contracts the run holds back from the manual book while it is on (or holds a position):
    # the largest size an enabled leg can place. The browser's cap for manual orders is
    # account.max_contracts minus this.
    reserved_contracts: int = 0


class DecisionInput(BaseModel):
    """One thing the strategy saw at a decision point (propbt/engine/decisions.py)."""
    key: str
    label: str
    value: Optional[Union[float, str]] = None
    unit: str = ""
    used: bool = True                         # False: context the rule does not read


class DecisionLevel(BaseModel):
    key: str
    label: str
    price: float
    role: str                                 # fair_value | swing | bos | sl | tp


class DecisionExecution(BaseModel):
    """What became of an entry decision: it fills at the NEXT bar's open, or is refused."""
    status: str                               # pending | filled | rejected | cancelled
    time: Optional[int] = None
    price: Optional[float] = None
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    contracts: Optional[int] = None
    reason: Optional[str] = None


class DecisionExit(BaseModel):
    entry_id: Optional[str] = None
    exit_type: str
    entry_price: Optional[float] = None
    exit_price: float
    points: Optional[float] = None
    pnl_usd: Optional[float] = None


class DecisionRecord(BaseModel):
    """A strategy decision (entry / skip) or the exit of the position it opened,
    written by the engine at the bar it was decided on."""
    id: str
    kind: str                                 # entry | skip | exit
    leg: Optional[str] = None
    session: Optional[str] = None
    trading_day: Optional[str] = None
    time: int                                 # the deciding bar's open time (unix s)
    code: str
    label: str
    short: str
    inputs: List[DecisionInput] = Field(default_factory=list)
    levels: List[DecisionLevel] = Field(default_factory=list)
    order: Optional[Dict[str, Union[float, int, str]]] = None
    execution: Optional[DecisionExecution] = None
    exit: Optional[DecisionExit] = None
    trade_key: Optional[str] = None
    trade_id: Optional[int] = None            # the journaled trade, once it has closed


class SessionDecisions(BaseModel):
    session_id: str
    config_id: Optional[str] = None
    config_label: Optional[str] = None
    interrupted: bool = False
    decisions: List[DecisionRecord] = Field(default_factory=list)


class CompareVariantRequest(BaseModel):
    """One strategy config to run over the window: a config file and the few knobs
    that differ from it (see compare_service.OVERRIDES for the accepted keys)."""
    label: Optional[str] = None
    config_id: str
    overrides: Dict[str, Union[float, int, str, bool]] = Field(default_factory=dict)


class CompareRequest(BaseModel):
    variants: List[CompareVariantRequest]
    # The window defaults to the session's own: its first bar to the bar the cursor is
    # on (never past it -- a compare must not show what the replay has not revealed).
    from_time: Optional[int] = None
    to_time: Optional[int] = None


class CompareTrade(BaseModel):
    entry_time: int
    exit_time: int
    side: str
    leg: Optional[str] = None
    session: Optional[str] = None
    entry_price: float
    exit_price: float
    exit_type: str
    pnl_usd: float
    r_multiple: Optional[float] = None


class CompareStats(BaseModel):
    trades: int
    wins: int
    win_rate: Optional[float] = None          # None with no trades
    expectancy_usd: Optional[float] = None
    expectancy_r: Optional[float] = None
    profit_factor: Optional[float] = None     # None with no losing trade
    net_pnl_usd: float
    max_drawdown_usd: float                   # peak-to-trough of the engine's per-bar equity
    final_balance: float
    rejections: int = 0
    decisions: Dict[str, int] = Field(default_factory=dict)


class CompareRun(BaseModel):
    key: str                                  # "a" .. "d"
    label: str
    config_id: str
    config_hash: str
    overrides: Dict[str, Union[float, int, str, bool]] = Field(default_factory=dict)
    summary: List[str] = Field(default_factory=list)
    # passed | failed | in_progress (the engine's Combine verdict) | no_rules (practice account)
    verdict: str
    verdict_detail: Optional[str] = None
    stats: CompareStats
    equity: List[List[float]] = Field(default_factory=list)   # [unix s, equity], thinned for drawing
    trades: List[CompareTrade] = Field(default_factory=list)
    opened_session_id: Optional[str] = None   # the replay session this run was opened as


class CompareWindow(BaseModel):
    symbol: str
    start: int                                # the first decision bar
    end: int                                  # the last bar the run was fed
    warmup_from: int
    bars: int
    start_balance: float


class CompareResult(BaseModel):
    id: str
    data_version: int = 1       # the session's bars (#47)
    session_id: str
    created_at: str
    window: CompareWindow
    runs: List[CompareRun]
    # R1: the engine convention every run in this result was made under (absent = 1: a result
    # stored before R1). Results of different conventions are not comparable.
    engine_convention: int = 1


class CompareEstimate(BaseModel):
    """What a compare would cost, before it starts (G11b): the window it covers and how long the
    engine is expected to take, from the speed measured on this machine (a default until one run
    has been timed)."""
    window_days: float
    window_bars: int
    variants: int
    total_bars: int                           # window_bars x variants: what the progress bar counts
    est_seconds: float
    basis: str                                # "measured" | "default"
    max_days: int


class CompareJob(BaseModel):
    """A compare running in the background. `fraction` counts bars fed to the engine over all variants."""
    id: str
    session_id: str
    status: str                               # running | done | cancelled | failed
    variants: int
    run_index: int                            # 0-based variant being run (== variants once done)
    run_label: Optional[str] = None
    bars_done: int
    bars_total: int
    fraction: float
    elapsed_seconds: float
    eta_seconds: Optional[float] = None       # None until there is enough progress to say
    compare_id: Optional[str] = None          # the stored result, once done
    error: Optional[str] = None


class SetAutopilotRequest(BaseModel):
    enabled: bool
    # Required to turn it on (the first time, or to start a fresh snapshot after a stop).
    config_id: Optional[str] = None


class SessionProgress(BaseModel):
    """How far a session's replay has come (home page cards). Trading days are
    the instrument's own trading days in the data (CME boundary), so holidays
    and gaps are not counted."""
    # 0..1 of the way from start to end_date; None for a session with no end.
    fraction: Optional[float] = None
    trading_days_total: Optional[int] = None
    trading_days_remaining: Optional[int] = None
    complete: bool = False
    trades: int = 0
    net_pnl_usd: float = 0.0
    win_rate: Optional[float] = None


class BacktestSessionSummary(BaseModel):
    id: str
    # Which bars the session was created on and always replays (#47). Absent = 1.
    data_version: int = 1
    # Optional display name; the UI falls back to "<assets> · <start date>".
    name: Optional[str] = None
    # Primary instrument (== assets[0]); kept because the chart/bars/trades
    # all key on a single symbol until multi-asset replay (G7).
    instrument: str
    assets: List[str] = Field(default_factory=list)
    base_timeframe: str
    # G5: the chart's timeframe and how far one replay step advances, each any
    # allowed timeframe at or above 1m. A session saved before G5 carries
    # neither; they load as base_timeframe (see bt_session_service._migrate).
    chart_timeframe: Optional[str] = None
    step_size: Optional[str] = None
    start_time: int
    # The cursor stops at this time (inclusive of the last bar at or before
    # it). None = no end (v1 sessions).
    end_date: Optional[int] = None
    # Whole contracts the Quick Buy/Sell uses; persisted per session.
    quick_quantity: int = 1
    # The session's strategy checklist (G3: rendered in the Place Order dialog;
    # the editor is G6). Empty for v1 sessions.
    checklist: List[str] = Field(default_factory=list)
    # G4: Scalper Mode's settings and armed state. None = never configured (the
    # defaults apply); a pre-G4 session.json validates unchanged.
    scalper: Optional[ScalperConfig] = None
    created_at: str
    updated_at: str
    # The open time of the last 1-minute bar revealed (G5: the cursor always
    # counts in 1m bars, whatever the chart timeframe or step size).
    cursor_time: int
    status: str  # "active" | "archived"
    account: SimAccountModel
    # G7: at most one open position per asset (the sim broker's single-position
    # rule, kept per instrument); they share the one cursor and the one account.
    positions: List[PersistedPosition] = Field(default_factory=list)
    working_orders: List[PersistedWorkingOrder] = Field(default_factory=list)
    # FXR_SPEC.md section C, phase F5: session-level journal notes (separate
    # from any one trade's own notes below). Optional/defaulted so every
    # session.json written before F5 still validates unchanged.
    notes: Optional[str] = None
    # FXR_SPEC.md section F, phase F7b: the optional discipline lock. Once a
    # trade (a position or a working order) has been placed, `lock_floor_time`
    # is the cursor time it was placed at, and the cursor can never be saved
    # before it. Optional/defaulted so every earlier session.json validates.
    discipline_lock: bool = False
    lock_floor_time: Optional[int] = None
    # R1: the convention this session's account was judged under when it was created (2 for a
    # session created after R1: flat by 16:10 on the preset, daily lock flattens). An older
    # session.json has no key: 1. An Autopilot run carries its own (`autopilot.convention`).
    engine_convention: int = 1
    # Filled only by GET /bt-sessions (the list), for prop sessions.
    prop_status: Optional[PropStatus] = None
    # Filled only by GET /bt-sessions (the list): the home page's progress bar.
    progress: Optional["SessionProgress"] = None
    # G10: the Autopilot run on this session (None = never switched on).
    autopilot: Optional[AutopilotState] = None


    @computed_field  # type: ignore[prop-decorator]
    @property
    def position(self) -> Optional[PersistedPosition]:
        """The first open position (the only one in a single-asset session) --
        kept for clients written before multi-asset; new code reads `positions`."""
        return self.positions[0] if self.positions else None


class DataDayFlag(BaseModel):
    """A data-quality flag (propbt/data/quality.py): replay shows it; the bars are untouched."""
    date: str                           # 'degraded': a UTC date; 'gap': a trading day
    kind: Literal["degraded", "gap"]


class RollSwitchModel(BaseModel):
    """A contract switch (data version 2): flat by `close_time`, new contract from `open_time` (unix seconds)."""
    close_time: int
    open_time: int
    from_contract: str
    to_contract: str


class BacktestSessionDetail(BacktestSessionSummary):
    # Per asset, the switches nothing may be held across. Empty for data version 1. Derived, never stored.
    roll_switches: Dict[str, List[RollSwitchModel]] = Field(default_factory=dict)
    # The version a NEW session would get, so the workspace can say when this one is older. Derived.
    current_data_version: int = 1
    # The flagged data days, for the workspace to say when the cursor is on one. Derived.
    data_flags: List[DataDayFlag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _derive_roll_switches(self) -> "BacktestSessionDetail":
        self.current_data_version = versions.default_version()
        days = quality.load_data_days()
        self.data_flags = [
            *[DataDayFlag(date=d.isoformat(), kind="gap") for d in sorted(days.excluded)],
            *[DataDayFlag(date=d.isoformat(), kind="degraded") for d in sorted(days.degraded)],
        ]
        self.roll_switches = {}
        for asset in (self.assets or [self.instrument]) if self.data_version != 1 else []:
            schedule = versions.roll_schedule(asset, self.data_version)
            self.roll_switches[asset] = [
                RollSwitchModel(
                    close_time=int(s.close_at.timestamp()), open_time=int(s.open_at.timestamp()),
                    from_contract=s.from_contract, to_contract=s.to_contract,
                )
                for s in schedule.switches
            ]
        return self


class UpdateSessionNotesRequest(BaseModel):
    notes: str


class UpdateSessionSettingsRequest(BaseModel):
    # Only the fields actually sent are applied (exclude_unset).
    name: Optional[str] = None
    quick_quantity: Optional[int] = None
    checklist: Optional[List[str]] = None
    scalper: Optional[ScalperConfig] = None
    # G5: the chart's timeframe / the step size; each any allowed timeframe.
    chart_timeframe: Optional[str] = None
    step_size: Optional[str] = None


class UpdateCursorRequest(BaseModel):
    cursor_time: int
    # F4: every cursor update also carries the FULL current broker state
    # (never a partial/optional patch) -- unambiguously distinguishes
    # "flat" (position=None) from "unchanged" without a separate sentinel,
    # since the frontend always knows its own current state at the moment
    # of any step. Also used standalone (cursor_time left at whatever it
    # already is) by every OTHER position-changing action (Buy/Sell/
    # Confirm/Close/partial-close/cancel-order/drag-modify) so a reload
    # never has to wait for the next replay step to see the latest trade.
    position: Optional[PersistedPosition] = None
    # G7: every open position (one per asset). Wins over the single `position`
    # above, which stays for clients written before multi-asset.
    positions: List[PersistedPosition] = Field(default_factory=list)
    working_orders: List[PersistedWorkingOrder] = Field(default_factory=list)

    @model_validator(mode="after")
    def _fold_legacy_position(self) -> "UpdateCursorRequest":
        if self.position is not None and not self.positions:
            self.positions = [self.position]
        return self


# --- FXR_SPEC.md section 2/6, phase F2: manual trades journaled from the
# sim broker. Deliberately reuses TradeRecord's exact field set (not a
# fresh shape) -- "keep manual trades schema-compatible with the existing
# trade-record model" is section 2's explicit instruction, so Dashboard/
# Compass/Monte-Carlo/MAE-MFE repoint in F6 with minimal change.

class CreateManualTradeRequest(BaseModel):
    entry_time: int
    exit_time: int
    instrument: str
    side: str
    leg: Optional[str] = None
    session: Optional[str] = None
    trading_day: Optional[str] = None
    size_contracts: int
    entry_price: float
    exit_price: float
    sl_price: Optional[float] = None
    tp_price: Optional[float] = None
    # G8: the stop the position carried at its fill (see TradeRecord.entry_sl_price).
    entry_sl_price: Optional[float] = None
    # The target at the fill (same rules as entry_sl_price; tp_price is the target at close).
    entry_tp_price: Optional[float] = None
    sl_points: Optional[float] = None
    tp_points: Optional[float] = None
    rr_planned: Optional[float] = None
    exit_type: str
    pnl_usd: float
    r_multiple: Optional[float] = None
    commission_usd: float
    mae_points: float
    mfe_points: float
    mae_r: Optional[float] = None
    mfe_r: Optional[float] = None
    bars_held: int
    # FXR_V2_SPEC.md section 3.6 (G2): partial exits. Every field above
    # describes THIS exit's slice. `trade_key` identifies the position the
    # slice belongs to: a request whose key matches an already-journaled trade
    # is merged into it as one more exit (record_trade), not stored as a second
    # trade. `initial_contracts` is the position's size at entry (the merged
    # trade's size_contracts) and `risk_usd` this slice's share of the risk
    # frozen at entry (so the merged R = total P&L / total risk).
    trade_key: Optional[str] = None
    initial_contracts: Optional[int] = None
    risk_usd: Optional[float] = None
    # Section 3.5 (G3): the Place Order dialog's tags / ticked checklist rules /
    # journal draft, applied when this request CREATES the trade (a later exit
    # merging into it leaves them alone).
    tags: List[str] = Field(default_factory=list)
    checklist: List[str] = Field(default_factory=list)
    notes: str = ""


# --- FXR_SPEC.md section C, phase F5: journaling on top of the auto-logged
# trade. A screenshot's BYTES live in their own file under the session's
# directory (bt_session_service._screenshots_dir), served back through a
# dedicated endpoint -- trades.json (and, via the account-balance write in
# record_trade, session.json) get rewritten on nearly every journal edit, so
# embedding a screenshot's data URL directly in either would mean re-writing
# every OTHER trade's screenshots, in full, on every single journal edit in
# the session. Only this lightweight reference is persisted in trades.json.

class Screenshot(BaseModel):
    id: str
    caption: Optional[str] = None
    # Which moment of the trade this captures -- "entry"/"exit" per
    # FXR_SPEC's own wording, or "custom" for any other capture the user
    # takes while reviewing. Display-only categorization, not enforced
    # against the trade's actual entry_time/exit_time.
    moment: str = "custom"
    # Where the frontend fetches the actual image bytes from (GET, served
    # by bt_sessions.get_screenshot) -- never the image data itself.
    url: str
    created_at: str


class TradeExit(BaseModel):
    """One exit of a (possibly partially closed) trade -- FXR_V2_SPEC.md 3.6."""
    time: int
    price: float
    contracts: int
    pnl_usd: float  # net of this exit's commission
    commission_usd: float
    exit_type: str
    risk_usd: Optional[float] = None
    # This exit's own max adverse excursion (points, entry..this exit): the
    # prop replay uses it as the low-equity point at THIS exit's time.
    mae_points: Optional[float] = None


class ManualTrade(TradeRecord):
    session_id: str
    # "manual" (the browser's sim broker) or "bot" (Autopilot, written only by the
    # server: CreateManualTradeRequest has no source, so a client cannot forge it).
    source: str = "manual"
    # Partial exits (3.6): one trade, several exits. The trade-level pnl_usd /
    # commission_usd / exit_price (contract-weighted) / exit_time (latest) /
    # r_multiple are aggregates over `exits`; size_contracts is the size at
    # entry, so a trade is still partly open while sum(exit contracts) <
    # size_contracts. Empty for trades journaled before G2 (one implicit exit).
    trade_key: Optional[str] = None
    exits: List[TradeExit] = Field(default_factory=list)
    # Journal fields (F5): absent from CreateManualTradeRequest below --
    # the sim broker journals a bare trade record the moment it closes
    # (F2), and these are filled in afterward via update_trade_journal (or,
    # for screenshots, add_trade_screenshot -- see that function's own
    # comment for why it's a separate endpoint from the rest). Tag taxonomy
    # is user-editable (FXR_SPEC section C) -- a flat freeform list, not a
    # fixed enum -- while grade/setup_name get their own dedicated fields
    # since the UI treats them as single-value pickers, not tags.
    notes: str = ""
    tags: List[str] = Field(default_factory=list)
    # The strategy-checklist rules that were ticked in the Place Order dialog.
    checklist: List[str] = Field(default_factory=list)
    setup_name: Optional[str] = None
    grade: Optional[str] = None  # "A" | "B" | "C" | None, validated in the service layer
    screenshots: List[Screenshot] = Field(default_factory=list)


class UpdateTradeJournalRequest(BaseModel):
    # Every field optional and merged via exclude_unset (not exclude_none):
    # a PATCH that only wants to set the grade must never accidentally null
    # out notes/tags it didn't mean to touch. Screenshots are deliberately
    # NOT here -- see add_trade_screenshot/delete_trade_screenshot below.
    notes: Optional[str] = None
    tags: Optional[List[str]] = None
    setup_name: Optional[str] = None
    grade: Optional[str] = None


class AddScreenshotRequest(BaseModel):
    # A data URL (what klinecharts' getConvertPictureUrl returns client-
    # side) -- decoded and written to its own file server-side; never
    # stored as-is (see Screenshot's own comment).
    data_url: str
    moment: str = "custom"
    caption: Optional[str] = None


class RecordTradeResponse(BaseModel):
    trade: ManualTrade
    session: BacktestSessionDetail


# --- FXR_V2_SPEC.md section 4 (G6): the home page and the setup form. ---

class InstrumentRange(BaseModel):
    """First and last 1-minute bar of an instrument's data (unix seconds)."""
    min: int
    max: int


class PropPreset(BaseModel):
    id: str
    label: str
    starting_balance: float
    rules: PropRules


class SessionSetupOptions(BaseModel):
    """What the New session form needs from the server: each asset's data
    range, the prop presets, and the default commission per contract."""
    ranges: Dict[str, InstrumentRange]
    presets: List[PropPreset]
    default_commissions: Dict[str, float]


class HomeKpis(BaseModel):
    trades: int = 0
    buys: int = 0
    sells: int = 0
    wins: int = 0
    win_rate: Optional[float] = None
    avg_time_in_trade_seconds: Optional[float] = None


class WeekdayWinRate(BaseModel):
    weekday: int  # 0 = Monday ... 6 = Sunday, the ET day the trade was entered
    label: str
    trades: int = 0
    wins: int = 0
    win_rate: Optional[float] = None


class HomeOverview(BaseModel):
    kpis: HomeKpis
    weekday: List[WeekdayWinRate]


# --- FXR_V2_SPEC.md section 6 (G7): the economic calendar. Only what is known
# in advance: when an event is scheduled, its name and its impact. News_events.csv
# carries no actual/forecast/previous values, and none is ever added: a scheduled
# event ahead of the cursor is fine to show, its outcome is not.

class NewsEvent(BaseModel):
    time: int  # unix seconds, the scheduled release
    event: str
    impact: str  # "high" (the only grade the calendar file lists)


# --- FXR_V2_SPEC.md section 6 (G8): the Analytics page and the prop-rules modal. ---

class RrRow(BaseModel):
    """One line of the RR simulator: every qualifying trade replayed with a
    target at `n` x its entry risk (n is None on the "as taken" line)."""
    n: Optional[int] = None
    trades: int
    wins: int
    win_rate: Optional[float] = None
    net_pnl_usd: float
    # None when there is no losing trade (an infinite factor).
    profit_factor: Optional[float] = None
    # Mean worst open loss before the trade ended, per trade.
    avg_drawdown_usd: Optional[float] = None
    avg_drawdown_r: Optional[float] = None


class RrSimulatorResponse(BaseModel):
    scope: str
    instrument: Optional[str] = None
    total_trades: int
    qualified: int
    # reason -> trades left out (no_stop_at_entry, still_open, ...)
    excluded: Dict[str, int] = Field(default_factory=dict)
    min_trades: int
    enough: bool
    rows: List[RrRow] = Field(default_factory=list)
    actual: Optional[RrRow] = None


class PeriodAverage(BaseModel):
    value: Optional[float] = None
    periods: int = 0


class AnalyticsStats(BaseModel):
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: Optional[float] = None
    net_pnl_usd: float = 0.0
    gross_profit_usd: float = 0.0
    gross_loss_usd: float = 0.0
    profit_factor: Optional[float] = None
    avg_win_usd: Optional[float] = None
    avg_loss_usd: Optional[float] = None
    # Mean realized R per trade, over the trades that have one (a stop defined 1R).
    avg_r: Optional[float] = None
    r_trades: int = 0
    # Mean planned R:R at entry: target distance / stop distance, over the trades
    # that recorded both an entry stop and an entry target.
    avg_planned_rr: Optional[float] = None
    planned_rr_trades: int = 0
    avg_gain_month: PeriodAverage = Field(default_factory=PeriodAverage)
    avg_gain_week: PeriodAverage = Field(default_factory=PeriodAverage)
    avg_gain_day: PeriodAverage = Field(default_factory=PeriodAverage)


class EquityStep(BaseModel):
    time: int
    pnl_usd: float  # cumulative net P&L after this exit


class PeriodBucket(BaseModel):
    key: str        # "2025-04" for a month, "0".."4" (Mon..Fri) for a weekday
    label: str
    trades: int
    wins: int
    net_pnl_usd: float
    win_rate: Optional[float] = None


class HeatOnWinners(BaseModel):
    """How far winning trades went against the entry before they won, in R
    (mae_r from the sim broker)."""
    sample: int = 0
    avg_r: Optional[float] = None
    max_r: Optional[float] = None
    min_r: Optional[float] = None


class AnalyticsSession(BaseModel):
    id: str
    name: str
    assets: List[str]


class AnalyticsSummary(BaseModel):
    run_id: str
    instrument: Optional[str] = None
    instruments: List[str] = Field(default_factory=list)
    sessions: List[AnalyticsSession] = Field(default_factory=list)
    starting_balance: Optional[float] = None
    stats: AnalyticsStats
    equity: List[EquityStep] = Field(default_factory=list)
    monthly: List[PeriodBucket] = Field(default_factory=list)
    weekday: List[PeriodBucket] = Field(default_factory=list)
    heat: HeatOnWinners = Field(default_factory=HeatOnWinners)


class PropRuleRow(BaseModel):
    key: str
    label: str
    value: str


class PropRestriction(BaseModel):
    key: str
    label: str
    detail: str
    on: bool


class PropProgress(BaseModel):
    """One progress card: `used` of `limit`, `left` to go. All dollars."""
    limit: Optional[float] = None
    used: float = 0.0
    left: Optional[float] = None
    fraction: float = 0.0   # used / limit, 0..1


class PropRulesStatus(BaseModel):
    """Where a prop session stands against its rules RIGHT NOW. Every number is
    read from propbt's PropRulesTracker after replaying the journaled trades (and
    the open position's float, passed in as `open_pnl`); the frontend renders it."""
    status: str                       # passed | failed | incomplete
    fail_reason: Optional[str] = None
    label: str
    starting_balance: float
    balance: float                    # realized
    open_pnl: float
    equity: float                     # realized + open
    profit: PropProgress              # target: used = realized profit
    max_loss: PropProgress            # used = how much of the loss budget is gone
    max_loss_floor: float
    max_loss_type: str
    max_loss_frozen: bool
    daily_loss: PropProgress
    daily_locked: bool
    day_start_balance: float
    target_hit: bool
    consistency_pct: Optional[float] = None
    consistency_passed: Optional[bool] = None
    best_day_pnl: Optional[float] = None
    # best_day_pnl / realized profit, the ratio the consistency rule limits (None until in profit).
    best_day_share: Optional[float] = None
    trading_days: int = 0
    rules: List[PropRuleRow] = Field(default_factory=list)
    restrictions: List[PropRestriction] = Field(default_factory=list)


# --- G9b: drawings, named layouts and style templates persisted with the session ----
# Drawings are the user's own visual notes, never a source of trades or P&L, so the
# backend stores them verbatim and validates only their envelope (id/name/points);
# every other field the chart wrote (styles, lock, visible, extendDataText) passes through.

class StoredOverlay(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=100)
    points: List[Dict[str, Any]] = Field(default_factory=list)


class IndicatorToggles(BaseModel):
    session_shading: bool = False
    fair_value: bool = False
    news_events: bool = False
    vwap: bool = False
    ema20: bool = False
    ema50: bool = False
    atr14: bool = False
    volume: bool = False


class StoredLayout(BaseModel):
    """A named chart layout: a snapshot of the chart's view (FXR_V2_SPEC.md section 7)."""
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=80)
    indicators: IndicatorToggles = Field(default_factory=IndicatorToggles)
    candle_type: str = Field(default="candles", max_length=40)
    timeframe: str = Field(default="5min", max_length=20)
    # The session's own drawings per instrument at the time the layout was saved.
    drawings: Dict[str, List[StoredOverlay]] = Field(default_factory=dict)
    shared_visible: bool = False

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class StyleTemplate(BaseModel):
    """A drawing style (colour + line width) the user can reapply."""
    id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=80)
    color: str = Field(min_length=1, max_length=40)
    width: float = Field(gt=0, le=20)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class SessionDrawings(BaseModel):
    """What one session keeps beside session.json (drawings.json)."""
    # The session's OWN drawings, per instrument. Never the shared layer.
    drawings: Dict[str, List[StoredOverlay]] = Field(default_factory=dict)
    layouts: List[StoredLayout] = Field(default_factory=list)
    # Whether the session's chart shows the shared layer (off until switched on).
    shared_visible: bool = False
    # Set once this session's data left browser storage for the server (the one-off
    # migration); a second import is then a no-op, so nothing is ever duplicated.
    imported_from_browser: bool = False


class UpdateSessionDrawingsRequest(BaseModel):
    """Only the fields sent change. `drawings` replaces the listed instruments' sets
    (an empty list clears one); instruments not listed are left alone."""
    drawings: Optional[Dict[str, List[StoredOverlay]]] = None
    layouts: Optional[List[StoredLayout]] = None
    shared_visible: Optional[bool] = None


class WorkspaceDrawings(BaseModel):
    """Drawing state that belongs to no single session: the shared layer (per
    instrument; also what the automated-run review chart draws on) and the style
    templates."""
    shared: Dict[str, List[StoredOverlay]] = Field(default_factory=dict)
    style_templates: List[StyleTemplate] = Field(default_factory=list)
    # The template new drawings are created with (None = the default style).
    new_drawing_template_id: Optional[str] = None
    imported_from_browser: bool = False


class UpdateWorkspaceDrawingsRequest(BaseModel):
    shared: Optional[Dict[str, List[StoredOverlay]]] = None
    style_templates: Optional[List[StyleTemplate]] = None
    new_drawing_template_id: Optional[str] = None


class SessionDrawingsImport(BaseModel):
    drawings: Dict[str, List[StoredOverlay]] = Field(default_factory=dict)
    layouts: List[StoredLayout] = Field(default_factory=list)
    shared_visible: bool = False


class BrowserDrawingsImport(BaseModel):
    """Everything the first G9 kept in browser storage, sent once."""
    shared: Dict[str, List[StoredOverlay]] = Field(default_factory=dict)
    style_templates: List[StyleTemplate] = Field(default_factory=list)
    new_drawing_template_id: Optional[str] = None
    sessions: Dict[str, SessionDrawingsImport] = Field(default_factory=dict)


class BrowserDrawingsImportResult(BaseModel):
    # Sessions whose data the server now holds (imported now, or already imported
    # earlier) -- the browser may drop its copy of exactly these.
    sessions_imported: List[str] = Field(default_factory=list)
    # Sessions this server has no directory for: nothing was written, and the
    # browser must keep its copy.
    sessions_missing: List[str] = Field(default_factory=list)
    # True once the shared layer and templates are on the server.
    workspace_imported: bool = False


# ---- E2 Pass Lab (docs/experiments/E2_prereg.md section 7): the shape of the results file, as served ----

class PassLabSampleRerun(BaseModel):
    enabled: bool
    reason: Optional[str] = None


class PassLabPlacebo(BaseModel):
    rotation_values: List[float]
    largest_rotation: float
    a_largest_gap: float
    a_rank: int
    above_rotations: bool
    label: str
    anti_a_largest: float


class PassLabMaxT(BaseModel):
    a_largest: Optional[float] = None
    seed_largest: List[Optional[float]]
    a_rank: Optional[int] = None
    zero_spread_configs: int
    zero_spread_a_above: int
    seed_undefined_cells: int


class PassLabGrossInterval(BaseModel):
    n_a: int
    n_null_mean: float
    a_mean_r: float
    null_mean_r: float
    diff: float
    ci: Dict[str, List[float]]
    primary_block: int
    seed_mean_range: List[float]


class PassLabGrossRow(BaseModel):
    signal_set: Literal["all", "ny"]
    target_r: float
    per_signal: PassLabGrossInterval
    per_trade: PassLabGrossInterval


class PassLabStress(BaseModel):
    pass_rate: float
    null_pass_rate: float
    gap: float
    gap_ci: List[float]


class PassLabInstrumentSummary(BaseModel):
    symbol: str
    n_nominal: int
    n_distinct: int
    n_starts: int
    largest_gap: float
    largest_gap_id: str
    evidence_ids: List[str]
    benchmark: List[float]
    touches: Dict[str, int]
    first_signal_session_share: Optional[Dict[str, float]] = None
    floor_overshoot_max: float
    placebo: PassLabPlacebo
    max_t: PassLabMaxT
    gross_r: List[PassLabGrossRow]


class PassLabStatus(BaseModel):
    available: bool
    # True whenever the numbers are the synthetic fixture: the panel shows its banner on this alone.
    synthetic: bool
    source: Optional[Literal["results", "fixture"]] = None
    caveat: Optional[str] = None
    headline: Optional[str] = None
    meta: Optional[Dict[str, Any]] = None
    stale_reasons: List[str] = Field(default_factory=list)
    pooled: Optional[Dict[str, Any]] = None
    sample_rerun: PassLabSampleRerun
    instruments: List[PassLabInstrumentSummary] = Field(default_factory=list)


class PassLabGridRow(BaseModel):
    id: str
    risk_usd: int
    target_r: float
    max_trades: int
    profit_stop: Optional[float] = None
    dll_on: bool
    consistency: float
    session_arm: str
    pass_rate: float
    null_pass_rate: float
    gap: float
    gap_ci: Dict[str, List[float]]
    accounts_per_pass: Optional[float] = None
    duplicate_of: Optional[str] = None
    duplicates: int
    evidence: bool
    t: Optional[float] = None
    placebo_gap_range: List[float]
    anti_a_gap: float


class PassLabNeighbour(BaseModel):
    risk_usd: int
    target_r: float
    gap: float


class PassLabTop10Row(PassLabGridRow):
    neighbours: List[PassLabNeighbour]
    stress: PassLabStress


class PassLabTop10(BaseModel):
    # Sent with the rows so the table cannot be drawn without it.
    caveat: str
    rows: List[PassLabTop10Row]


class PassLabToPass(BaseModel):
    median_days: Optional[float] = None
    p90_days: Optional[float] = None
    median_trades: Optional[float] = None
    p90_trades: Optional[float] = None


class PassLabConfigDetail(PassLabGridRow):
    pass_rate_ci: List[float]
    null_pass_rate_ci: List[float]
    null_seed_range: List[float]
    null_accounts_per_pass: Optional[float] = None
    to_pass: PassLabToPass
    null_to_pass: PassLabToPass
    days_to_pass_hist: List[int]
    null_days_to_pass_hist: List[float]
    fail_split: Dict[str, float]
    null_fail_split: Dict[str, float]
    accounts_curve: List[Optional[float]]
    accounts_curve_fixed_set: List[Optional[float]]
    accounts_curve_independent: List[float]
    null_accounts_curve: List[Optional[float]]
    null_accounts_curve_fixed_set: List[Optional[float]]
    null_accounts_curve_independent: List[float]
    gap_by_year: Dict[str, float]
    long_fraction: Optional[float] = None
    session_share: Optional[Dict[str, float]] = None
    null_session_share: Optional[Dict[str, float]] = None
    cap_bind_rate: Optional[float] = None
    floor_overshoot_rate: Optional[float] = None
    sample_start: Dict[str, Optional[str]]


class PassLabSampleJob(BaseModel):
    job_id: str
    status: str


# ---- Eval Lab (#38). The row and detail shapes are Pass Lab's, with the dimensions a strategy lacks left null. ----


class EvalLabStrategy(BaseModel):
    id: str
    name: str                          # what the UI shows instead of the id
    code: Optional[str] = None         # the experiment code (A1), shown as a small tag beside the name
    kind: Literal["native", "trades"]
    sizing: Literal["risk", "contracts"]
    dimensions: List[str]
    params: Dict[str, Any]
    symbol: Optional[str] = None       # set for an imported trade list: the one market it exists on
    data_version: Optional[int] = None


class EvalLabReconciliation(BaseModel):
    trades: int
    share_within: Optional[float] = None       # level mode: outside roll weeks, an unmatched trade counts as a miss
    median_abs_points: Optional[float] = None
    max_abs_points: Optional[float] = None
    our_total_points: float
    their_total_points: float
    total_diff_points: float
    total_share: Optional[float] = None
    accepted: bool
    reversals_closed_early: int = 0
    fill_mode_requested: str = "bar"
    fill_mode_used: str = "bar"
    mode_evidence: Dict[str, Any] = {}
    # level mode only
    share_within_all: Optional[float] = None
    share_within_roll_weeks: Optional[float] = None
    matched: Dict[str, int] = {}
    unmatched_by_reason: Dict[str, int] = {}
    unmatched: List[Dict[str, Any]] = []
    offsets: Dict[str, Any] = {}
    totals: Dict[str, Any] = {}            # all trades (unmatched at TradingView's prices) and matched only
    unmatched_share: Dict[str, Any] = {}
    unmatched_note: str = ""
    # worked out by the API for the report
    matched_trades: Optional[int] = None
    matched_share: Optional[float] = None
    totals_rows: List[Dict[str, Any]] = []  # label, trades, our_points, tradingview_points, difference_points


class EvalLabImport(BaseModel):
    id: str
    strategy: str
    name: str
    symbol: str
    data_version: int
    bar_minutes: int
    chart_timezone: str
    tolerance: Dict[str, float]
    fill_mode: str = "bar"
    reconciliation: EvalLabReconciliation
    label: str = ""                        # the name the UI shows
    created_utc: str = ""
    n_results: int = 0
    reused: bool = False                   # this file and these settings were imported before; nothing new was stored


class EvalLabImportDeleted(BaseModel):
    id: str
    deleted_results: int


class EvalLabSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: str
    symbol: str
    data_version: int
    risk_usd: Optional[List[float]] = None
    contracts: Optional[List[int]] = None
    target_r: Optional[List[float]] = None
    max_trades: Optional[List[int]] = None
    profit_stop: Optional[List[Optional[float]]] = None
    dll_on: Optional[List[bool]] = None
    consistency: Optional[List[float]] = None
    session_arm: Optional[List[str]] = None
    seeds: Optional[int] = None
    horizon_days: Optional[int] = None


class EvalLabStarted(BaseModel):
    id: str
    pid: int


class EvalLabJob(BaseModel):
    id: str
    status: Literal["queued", "running", "done", "failed", "cancelled", "interrupted"]
    stage: str
    done: int
    total: int
    eta_seconds: Optional[int] = None
    spec: Dict[str, Any]
    started_utc: str
    finished_utc: Optional[str] = None
    heartbeat_utc: str
    message: Optional[str] = None
    error: Optional[str] = None
    has_results: bool


class EvalLabResultLine(BaseModel):
    job: str
    headline: str
    caveat: str
    spec: Dict[str, Any]
    created_utc: str
    # False when the simulator, strategy or rules changed after this job ran: the numbers are from older code.
    current: bool = True


class EvalLabGridRow(BaseModel):
    id: str
    risk_usd: Optional[float] = None
    contracts: Optional[int] = None
    target_r: Optional[float] = None
    max_trades: Optional[int] = None
    profit_stop: Optional[float] = None
    dll_on: bool
    consistency: float
    session_arm: Optional[str] = None
    pass_rate: float
    null_pass_rate: float
    gap: float
    gap_ci: Dict[str, List[float]]
    accounts_per_pass: Optional[float] = None
    duplicate_of: Optional[str] = None
    duplicates: int
    evidence: bool
    signals_total: int
    signals_skipped: int
    skipped_share: Optional[float] = None


class EvalLabTopRow(EvalLabGridRow):
    neighbours: List[Dict[str, float]]


class EvalLabRegister(BaseModel):
    configs_evaluated: int
    distinct_outcomes: int
    jobs: int
    variants: List[str]
    benchmark: Optional[List[float]] = None


class EvalLabVerdict(BaseModel):
    edge: bool                         # at least one config meets the evidence rule
    title: str
    detail: str


class EvalLabResult(BaseModel):
    # The caveat travels with every table, so none can be drawn without it: one line, and the full sentences.
    caveat: str
    caveat_short: str
    strategy_name: str
    verdict: EvalLabVerdict
    headline: str
    meta: Dict[str, Any]
    spec: Dict[str, Any]
    n_nominal: int
    n_distinct: int
    benchmark: List[float]
    register_: EvalLabRegister = Field(alias="register")
    largest_gap: float
    largest_gap_id: str
    evidence_ids: List[str]
    top: List[EvalLabTopRow]


class EvalLabConfigDetail(EvalLabGridRow):
    pass_rate_ci: List[float]
    null_pass_rate_ci: List[float]
    null_seed_range: List[float]
    null_accounts_per_pass: Optional[float] = None
    to_pass: PassLabToPass
    null_to_pass: PassLabToPass
    days_to_pass_hist: List[int]
    null_days_to_pass_hist: List[float]
    fail_split: Dict[str, float]
    null_fail_split: Dict[str, float]
    accounts_curve: List[Optional[float]]
    accounts_curve_fixed_set: List[Optional[float]]
    accounts_curve_independent: List[float]
    null_accounts_curve: List[Optional[float]]
    null_accounts_curve_fixed_set: List[Optional[float]]
    null_accounts_curve_independent: List[float]
    gap_by_year: Dict[str, float]
    long_fraction: Optional[float] = None
    session_share: Optional[Dict[str, float]] = None
    null_session_share: Optional[Dict[str, float]] = None
    cap_bind_rate: Optional[float] = None
    floor_overshoot_rate: Optional[float] = None
    skipped_per_attempt: float
    sample_start: Dict[str, Optional[str]]


class EvalLabPreview(BaseModel):
    job_id: str
    n_configs: int
    cached: bool                       # results for exactly this spec already exist
    status: Optional[str] = None       # the state of an existing job for this spec
    needs_parity: bool
    reason: Optional[str] = None       # in words: why Run is not possible yet
    parity_command: Optional[str] = None
    spec: Dict[str, Any]               # the spec as the strategy can run it


class EvalLabSampleDay(BaseModel):
    date: str
    end_balance: float
    daily_pnl: float
    floor_after: float
    floor_frozen: bool
    daily_loss_locked: bool


class EvalLabSample(BaseModel):
    job: str
    config_id: str
    outcome: Literal["passed", "failed"]
    start_date: str
    granularity: str
    status: str
    fail_reason: Optional[str] = None
    start_balance: float
    target_balance: float
    initial_floor: float
    days: List[EvalLabSampleDay]


class EvalLabIdeaResult(BaseModel):
    job: str
    strategy: str
    symbol: str
    data_version: int
    created_utc: str
    current: bool                      # False when the code or rules changed after this job ran
    first_start: str
    last_start: str
    best: EvalLabGridRow               # the job's best config, so never shown without the caveat
    evidence_count: int
    n_configs: int
    verdict: EvalLabVerdict
    caveat: str
    caveat_short: str


class EvalLabPassLabRow(BaseModel):
    risk_usd: float
    target_r: float
    max_trades: Optional[int] = None
    profit_stop: Optional[float] = None
    dll_on: bool
    consistency: float
    session_arm: Optional[str] = None
    pass_rate: float
    null_pass_rate: float
    gap: float
    gap_ci: Dict[str, List[float]]
    evidence: bool


class EvalLabPassLabResult(BaseModel):
    symbol: str
    data_version: int
    n_configs: int
    first_start: str
    last_start: str
    best: EvalLabPassLabRow            # the highest raw pass rate, so never shown without random entries and caveat
    headline: str
    caveat_short: str
    caveat: str


class EvalLabIdea(BaseModel):
    id: str
    name: str
    code: Optional[str] = None
    stage_label: Optional[str] = None  # replaces the stage's usual name
    from_pass_lab: bool = False        # its numbers are E2's, in `pass_lab`, when that file is on this server
    pass_lab: List[EvalLabPassLabResult] = []
    rules: str
    stage: Optional[Literal["written", "pine_screen", "eval_lab", "fresh_data", "paper", "eval_gate"]] = None
    status: Literal["active", "killed", "unlogged"]
    kill_reason: Optional[str] = None
    strategies: List[str]
    log: Optional[str] = None
    results: List[EvalLabIdeaResult]
