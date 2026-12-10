"""Autopilot (FXR_V2_SPEC.md section 8, G10a): the propbt strategy trading a replay
session, bar by bar, on the session's own account.

The real engine runs it. One `propbt.engine.stepper.EngineStepper` per session
holds the bot's broker, portfolio and prop-rule tracker; the strategy is the
session-open legs built from a stored config snapshot; the server feeds it the
1-minute bars the replay has revealed (never one past the cursor) and journals
what it books as `source="bot"` trades. The browser renders; it computes
nothing here, and cannot forge a bot trade (the manual-trade request has no
`source`).

Conventions kept exactly as the offline backtest has them (they are the same
code): decide on the CLOSE of bar t, fill at the OPEN of t+1 plus the engine's
slippage, round-turn commission at exit, SL beats TP inside one bar, one
position per symbol, daily-lock / MLL flatten at the bar's close. Parity with
`run_backtest(df[warm-up:end], trading_start_ts=<activation bar>)` is exact for
an uninterrupted run and is tested through this service end to end.

Where the bot and the manual book meet (G10a = a shared ledger):
  * trades, balance, journal, analytics and the verdict are one account's;
  * the bot's own gating (daily lock, MLL, position cap) sees only bot P&L and
    bot contracts -- coupling it to manual exposure is G10b;
  * the verdict for a session with bot activity is a per-bar walk
    (manual_analytics.replay_prop_rules_per_bar): bot exposure marked at the
    bar's close (the engine's rule), manual exposure at the bar's extreme (the
    journal's MAE rule).

State: `session.json["autopilot"]` (the run), `autopilot_equity.jsonl` (one
[time, balance, equity, trading_day] row per bar the engine consumed -- the
engine's own equity log, which the verdict walk reads), and the bot's trades in
`trades.json`. After a restart the stepper is rebuilt from the stored snapshot;
if the rebuilt trades are not exactly the journaled ones the run stops with
status "error" instead of carrying on from a state it cannot account for.
"""
from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yaml

from app.backend import models
from app.backend.services import account_book, bar_service, prop_presets
from app.backend.services import bt_session_service as bts
from propbt.data import versions
from propbt.config import CONFIG_DIR, PropRulesConfig, contract_weight, load_contracts, load_execution, load_sessions
from propbt.engine.decisions import DecisionLog
from propbt.engine.events import Fill, FillType
from propbt.engine.prop_rules import PropRulesTracker
from propbt.engine.convention import V1, V2, V3, EngineConvention
from propbt.engine.stepper import EngineStepper
from propbt.reporting import run_bundle as rb
from propbt.reporting.metrics import Trade, pair_trades
from propbt.sim.combine import DEFAULT_WARMUP_DAYS
from propbt.strategy.combined import build_combined_strategy_factory
from propbt.strategy.session_open import SessionOpenRunConfig, parse_session_open_config

SUPPORTED_LEGS = ("continuation", "mean_reversion")
TERMINAL = ("failed", "passed", "error")
EQUITY_FILE = "autopilot_equity.jsonl"
ACCOUNT_FILE = "autopilot_account.jsonl"
COUPLING_VERSION = 2
# R1: 2 = worst-point marking + worse-of forced flatten (propbt/engine/convention.py). A run that has
# no `convention` key was journaled under 1 and is rebuilt under 1, so its trades never move. R2: 3 = and
# the position cap in mini-equivalents; a run stored under 2 is rebuilt under 2 (cap counted in contracts).
CONVENTION_VERSION = 3
DECISIONS_FILE = "decisions.jsonl"

# A practice account has no rules to be judged by; the engine still needs a tracker,
# so it gets one that can never trip (the bot is then limited only by the cap, if any).
_NEVER = 1e12


# ----------------------------------------------------------------------------
# strategy configs
# ----------------------------------------------------------------------------

def _enabled_legs(raw: dict) -> Tuple[List[str], List[str]]:
    """(legs Autopilot can run that the config enables, enabled legs it cannot run)."""
    supported: List[str] = []
    unsupported: List[str] = []
    for name, spec in (raw.get("legs") or {}).items():
        if not isinstance(spec, dict) or not spec.get("enabled", False):
            continue
        if name == "news":
            for sub in ("continuation", "mean_reversion"):
                s = spec.get(sub)
                if isinstance(s, dict) and s.get("enabled", False):
                    unsupported.append(f"news_{sub}")
        elif name in SUPPORTED_LEGS:
            supported.append(name)
        else:
            unsupported.append(name)
    return supported, unsupported


def _summary_lines(run_cfg: SessionOpenRunConfig) -> List[str]:
    out = []
    c = run_cfg.continuation
    if c is not None:
        out.append(
            f"continuation · {'/'.join(c.sessions)} · {c.direction_method}, {c.observation_window_minutes} min window"
            f" · SL {c.sl_points:g} pt · RR {c.rr:g} · {c.contracts} ct"
        )
    m = run_cfg.mean_reversion
    if m is not None:
        out.append(
            f"mean reversion · {'/'.join(m.sessions)} · {m.direction_mode}, up to {m.max_trades_per_session}/session"
            f" · SL {m.sl_points:g} pt · RR {m.rr:g} · {m.contracts} ct"
        )
    return out


def _check_config(raw: dict, config_id: str) -> Tuple[Optional[SessionOpenRunConfig], List[str], Optional[str]]:
    """(parsed config, enabled supported legs, reason it cannot run or None)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("legs"), dict) or "symbol" not in raw:
        return None, [], "This file is not a strategy: it has no symbol or trading legs."
    supported, unsupported = _enabled_legs(raw)
    if unsupported:
        return None, supported, (
            f"It also trades {', '.join(u.replace('_', ' ') for u in unsupported)}, which Autopilot cannot run yet, and Autopilot will not run only "
            f"part of a strategy. Use a version of this strategy with those legs turned off."
        )
    if not supported:
        return None, supported, "None of its legs are ones Autopilot can run (it runs continuation and mean reversion)."
    try:
        return parse_session_open_config(raw), supported, None
    except (KeyError, ValueError, TypeError) as e:
        return None, supported, f"This strategy could not be read: {e}"


def list_configs() -> List[models.AutopilotConfigInfo]:
    out: List[models.AutopilotConfigInfo] = []
    for path in sorted(CONFIG_DIR.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            continue
        if not isinstance(raw, dict) or not isinstance(raw.get("legs"), dict) or "symbol" not in raw:
            continue  # contracts.yaml, sessions.yaml, ... are not strategies
        run_cfg, legs, reason = _check_config(raw, path.stem)
        _, unsupported = _enabled_legs(raw)
        out.append(models.AutopilotConfigInfo(
            id=path.stem, label=path.stem.replace("_", " "), symbol=str(raw["symbol"]),
            legs=legs + unsupported, summary=_summary_lines(run_cfg) if run_cfg else [],
            supported=reason is None, reason=reason,
        ))
    return out


def _config_text(config_id: str) -> str:
    if "/" in config_id or "\\" in config_id or config_id.startswith("."):
        raise bts.InvalidSessionRequest(f"unknown strategy config {config_id!r}")
    path = CONFIG_DIR / f"{config_id}.yaml"
    if not path.is_file():
        raise bts.InvalidSessionRequest(f"unknown strategy config {config_id!r}")
    return path.read_text(encoding="utf-8")


def _snapshot(config_id: str, text: str) -> dict:
    raw = yaml.safe_load(text)
    run_cfg, _, reason = _check_config(raw, config_id)
    if reason is not None or run_cfg is None:
        raise bts.InvalidSessionRequest(f"Autopilot cannot start: {reason}")
    return {
        "config_id": config_id,
        "config_label": config_id.replace("_", " "),
        "config_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12],
        "config_yaml": text,
        "symbol": run_cfg.symbol,
    }


@lru_cache(maxsize=32)
def _parsed(text: str) -> SessionOpenRunConfig:
    return parse_session_open_config(yaml.safe_load(text))


def _run_cfg(ap: dict) -> SessionOpenRunConfig:
    return _parsed(ap["config_yaml"])


# Static config files, read once (every cursor save would otherwise re-parse them).
@lru_cache(maxsize=None)
def _contracts():
    return load_contracts()


@lru_cache(maxsize=None)
def _sessions_cfg():
    return load_sessions()


def _new_strategy(ap: dict, decisions: Optional[DecisionLog] = None):
    """A FRESH strategy: legs keep per-session state that must not carry over. The run's
    decision log (write-only) is shared by every strategy the run attaches."""
    return build_combined_strategy_factory(_run_cfg(ap), _sessions_cfg(), None, recorder=decisions)()


# ----------------------------------------------------------------------------
# the engine for one session
# ----------------------------------------------------------------------------

@dataclass
class _Live:
    stepper: EngineStepper
    decisions: DecisionLog
    rows_written: int = 0       # equity_log rows already in autopilot_equity.jsonl
    fills_seen: int = 0         # engine fills already looked at for closed trades
    book: Optional[account_book.ManualBook] = None   # the manual book the engine is coupled to (coupling 2)
    seeds: Optional[list] = None                     # observations from before the bot was on
    account_written: int = 0    # account_log rows already in autopilot_account.jsonl


_LIVE: Dict[Tuple[str, str], _Live] = {}


def _key(session_id: str) -> Tuple[str, str]:
    return (str(bts._session_dir(session_id).parent), session_id)


def forget(session_id: str) -> None:
    _LIVE.pop(_key(session_id), None)


def engine_config(data: dict) -> PropRulesConfig:
    """What the bot's tracker enforces: the session's own rules (the same config
    the verdict is judged by), or a never-tripping one on a practice account."""
    acct = data["account"]
    start = float(acct["starting_balance"])
    commissions = dict(acct.get("commissions") or {})
    rules = prop_presets.rules_for_saved_account(acct)
    if rules is not None:
        return prop_presets.engine_config(rules, start, commissions)
    return PropRulesConfig(
        start_balance=start, profit_target=_NEVER, mll_initial_offset=_NEVER,
        mll_freeze_trigger_balance=None, mll_freeze_floor=None, daily_loss_limit=None,
        consistency_max_pct=None, max_open_contracts=acct.get("max_contracts"),
        commissions=commissions, mll_type="static",
    )


def _unix(ts: pd.Timestamp) -> int:
    return int(ts.value // 1_000_000_000)


def _ts(t: int) -> pd.Timestamp:
    return pd.Timestamp(t, unit="s", tz="UTC")


def news_events_for(data: dict) -> Optional[List[pd.Timestamp]]:
    """The high-impact calendar the engine refuses entries around, when this session's rules
    have no-news on (the same file and events the chart and `_check_book` use), else None."""
    rules = (data.get("account") or {}).get("prop_rules") or {}
    if not rules.get("no_news"):
        return None
    from app.backend.services import news_service

    return [_ts(e.time) for e in news_service.all_events()]


def convention_for(ap: Optional[dict]) -> EngineConvention:
    """The engine convention a run was started under (absent = 1, the legacy close-marked one)."""
    version = int(ap.get("convention", 1)) if ap else 1
    return V3 if version >= 3 else V2 if version >= 2 else V1


def is_coupled(ap: Optional[dict]) -> bool:
    return bool(ap) and int(ap.get("coupling", 1)) >= COUPLING_VERSION


def _book_for(session_id: str, data: dict) -> account_book.ManualBook:
    """The session's manual book as of what is journaled and saved right now."""
    micro_weight = float(((data["account"].get("prop_rules") or {}).get("micro_weight")) or 1.0)
    return account_book.ManualBook(
        _contracts(), data["instrument"], micro_weight, data_version=bts.data_version_of(data),
    ).refresh(bts._read_trades(session_id), data.get("positions") or [])


def _seeded(data: dict, book: account_book.ManualBook, trading_start: pd.Timestamp):
    """A tracker that has already watched the manual account up to the activation bar (so the
    trailing floor, the day's start balance and the consistency days are the ACCOUNT's), and the
    observations it was given. A session with no manual history gets a fresh tracker."""
    cfg = engine_config(data)
    tracker = PropRulesTracker(cfg)
    obs = book.seed_observations(trading_start, cfg.start_balance, cfg.mll_type == "intraday_trailing", _sessions_cfg())
    for ts, day, bal, eq, _ in obs:
        tracker.on_bar(ts, day, bal, eq)
    return tracker, obs


def _new_stepper(
    data: dict, ap: dict, trading_start: Optional[pd.Timestamp], decisions: DecisionLog,
    book: Optional[account_book.ManualBook] = None, tracker: Optional[PropRulesTracker] = None,
) -> EngineStepper:
    return EngineStepper(
        symbol=ap["symbol"], contracts=_contracts(), prop_rules_config=engine_config(data),
        sessions_config=_sessions_cfg(), slippage_ticks=int(ap["slippage_ticks"]),
        strategy=None, trading_start_ts=trading_start, decisions=decisions,
        news_events=news_events_for(data), overlay=book, prop_rules=tracker,
        convention=convention_for(ap),
        roll_schedule=versions.roll_schedule(ap["symbol"], bts.data_version_of(data)),
    )


def _reveal(frame: pd.DataFrame, after: Optional[pd.Timestamp], upto: pd.Timestamp) -> pd.DataFrame:
    """Bars with after < ts <= upto. `upto` is the cursor: this is the only place the
    server reads bars for a bot, and it can never hand over a bar past it."""
    lo = 0 if after is None else int(frame.index.searchsorted(after, side="right"))
    hi = int(frame.index.searchsorted(upto, side="right"))
    chunk = frame.iloc[lo:hi]
    assert len(chunk) == 0 or chunk.index[-1] <= upto
    return chunk


def _equity_path(session_id: str) -> Path:
    return bts._session_dir(session_id) / EQUITY_FILE


def read_equity_rows(session_id: str) -> List[Tuple[int, float, float, str]]:
    """The engine's per-bar log of the bot's account: (time, balance, equity, trading_day)."""
    path = _equity_path(session_id)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            t, b, e, d, *_low = json.loads(line)    # R1 rows carry the bar's worst equity as a 5th element
            out.append((int(t), float(b), float(e), d))
    return out


def _row_json(r) -> str:
    row = [_unix(r.ts), float(r.balance), float(r.equity), r.trading_day.isoformat()]
    if r.equity_low is not None:
        row.append(float(r.equity_low))
    return json.dumps(row)


def _flush_equity(session_id: str, live: _Live) -> None:
    rows = live.stepper.equity_log[live.rows_written:]
    if not rows:
        return
    with open(_equity_path(session_id), "a", encoding="utf-8") as f:
        f.write("\n".join(_row_json(r) for r in rows) + "\n")
    live.rows_written += len(rows)


def _rewrite_equity(session_id: str, live: _Live) -> None:
    path = _equity_path(session_id)
    log = live.stepper.equity_log
    path.write_text("".join(_row_json(r) + "\n" for r in log), encoding="utf-8")
    live.rows_written = len(log)


# ---- the account's observations (coupling 2) -------------------------------------------
# One JSON row per observation the tracker was given: [unix, trading_day, balance, equity, bar_row].
# Seeds (the manual history before the bot was on) come first, then the engine's. The verdict
# is a replay of this file through a fresh tracker.

def _account_path(session_id: str) -> Path:
    return bts._session_dir(session_id) / ACCOUNT_FILE


def _account_row(r) -> str:
    ts, day, bal, eq, bar_row, *curve = r        # convention 2 adds the curve's equity as a 6th element
    row = [_unix(ts), day.isoformat(), float(bal), float(eq), 1 if bar_row else 0]
    if curve and curve[0] is not None:
        row.append(float(curve[0]))
    return json.dumps(row)


def read_account_rows(session_id: str) -> List[tuple]:
    """(unix, trading_day, balance, equity, is_bar_row[, curve_equity]); the last is only on a
    convention-2 bar row, where `equity` is the worst point the rules saw and `curve_equity` the
    one the equity curve draws."""
    path = _account_path(session_id)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            t, d, b, e, k, *curve = json.loads(line)
            out.append((int(t), d, float(b), float(e), bool(k), *(float(c) for c in curve[:1])))
    return out


def _flush_account(session_id: str, live: _Live) -> None:
    rows = live.stepper.account_log[live.account_written:]
    if not rows:
        return
    with open(_account_path(session_id), "a", encoding="utf-8") as f:
        f.write("".join(_account_row(r) + "\n" for r in rows))
    live.account_written += len(rows)


def _rewrite_account(session_id: str, live: _Live) -> None:
    rows = list(live.seeds or []) + list(live.stepper.account_log)
    _account_path(session_id).write_text("".join(_account_row(r) + "\n" for r in rows), encoding="utf-8")
    live.account_written = len(live.stepper.account_log)


# ---- decision records ---------------------------------------------------------------
# One JSON object per line. A record is written when it is made and again whenever the
# broker completes it (the fill, a rejection, the exit); the last line for an id wins.

def _decisions_path(session_id: str) -> Path:
    return bts._session_dir(session_id) / DECISIONS_FILE


def _flush_decisions(session_id: str, live: _Live) -> None:
    changed = live.decisions.drain_dirty()
    if not changed:
        return
    with open(_decisions_path(session_id), "a", encoding="utf-8") as f:
        f.write("".join(json.dumps(r) + "\n" for r in changed))


def _rewrite_decisions(session_id: str, live: _Live) -> None:
    live.decisions.drain_dirty()
    _decisions_path(session_id).write_text(
        "".join(json.dumps(r) + "\n" for r in live.decisions.records), encoding="utf-8")


def read_decision_records(session_id: str) -> List[dict]:
    """The run's stored records, in the order they were decided."""
    path = _decisions_path(session_id)
    if not path.exists():
        return []
    by_id: Dict[str, dict] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line:
            rec = json.loads(line)
            by_id[rec["id"]] = rec
    return list(by_id.values())


def session_decisions(session_id: str, data: dict, brief: bool = False) -> models.SessionDecisions:
    """What the run decided so far, as of the session's cursor. The engine can only have
    consumed bars <= the cursor, so nothing later exists; the cut here is belt and braces,
    and a fill stamped past the cursor is shown as still pending, never as known.
    `brief` leaves out each record's `inputs` (the chart only needs the marker); one
    record's full form is `decision_record`."""
    ap = data.get("autopilot")
    if not ap:
        return models.SessionDecisions(session_id=session_id)
    if not _decisions_path(session_id).exists():
        # A run from before decision records existed: replaying the stored run writes them
        # (the same rebuild a restart does), so its markers appear without a further step.
        _live_for(session_id, copy.deepcopy(data))
    cursor = int(data["cursor_time"])
    trade_ids = {t.get("trade_key"): t["trade_id"] for t in bts._read_trades(session_id) if t.get("trade_key")}
    out: List[models.DecisionRecord] = []
    for rec in read_decision_records(session_id):
        if rec["time"] > cursor:
            continue
        ex = rec.get("execution")
        if ex and ex.get("time") is not None and ex["time"] > cursor:
            rec = {**rec, "execution": {"status": "pending"}, "trade_key": None}
        item = models.DecisionRecord.model_validate(rec)
        item.trade_id = trade_ids.get(rec.get("trade_key"))
        if brief:
            item.inputs = []
        out.append(item)
    return models.SessionDecisions(
        session_id=session_id, config_id=ap["config_id"], config_label=ap["config_label"],
        interrupted=bool(ap.get("interrupted")), decisions=out,
    )


def decision_record(session_id: str, data: dict, decision_id: str) -> Optional[models.DecisionRecord]:
    """One record in full (inputs included), or None when it does not exist yet."""
    for rec in session_decisions(session_id, data).decisions:
        if rec.id == decision_id:
            return rec
    return None


# ---- trades ------------------------------------------------------------------

def _risk_by_leg(run_cfg: SessionOpenRunConfig, symbol: str) -> Dict[str, float]:
    spec = _contracts()[symbol]
    out: Dict[str, float] = {}
    if run_cfg.continuation is not None:
        c = run_cfg.continuation
        out["continuation"] = c.sl_points * spec.point_value * c.contracts
    if run_cfg.mean_reversion is not None:
        m = run_cfg.mean_reversion
        out["mean_reversion"] = m.sl_points * spec.point_value * m.contracts
    return out


def _closed_trades(stepper: EngineStepper, risk_by_leg: Dict[str, float]) -> List[Tuple[Trade, Fill]]:
    """The run's round trips in order, each with its entry fill (for the order's
    decision time). Pairing is metrics.pair_trades itself, one entry/exit at a time."""
    session_by_ts = stepper.frame["session"] if stepper.frame is not None else None
    out: List[Tuple[Trade, Fill]] = []
    entry: Optional[Fill] = None
    for f in stepper.portfolio.fills:
        if f.fill_type is FillType.ENTRY:
            entry = f
        elif entry is not None:
            [trade] = pair_trades([entry, f], session_by_ts, risk_by_leg)
            out.append((trade, entry))
            entry = None
    return out


def _segment_of(ap: dict, decided: Optional[pd.Timestamp]) -> int:
    if decided is None:
        return 0
    t = _unix(decided)
    idx = 0
    for i, seg in enumerate(ap["segments"]):
        if seg["on_time"] <= t:
            idx = i
    return idx


def _trade_dict(session_id: str, ap: dict, stepper: EngineStepper, trade: Trade, entry: Fill, trade_id: int) -> dict:
    row = rb.build_trades_frame([trade], stepper.frame, trade.symbol, _sessions_cfg()).iloc[0]

    def opt(v):
        return None if pd.isna(v) else float(v)

    exit_price = float(trade.exit_price)
    exit_t = _unix(trade.exit_ts)
    # a no-overnight / no-weekend flatten journals as the manual broker's `session_close`
    # (a contract switch is `closed_for_roll` for both brokers: the engine's own value)
    exit_type = "session_close" if trade.exit_type is FillType.SESSION_CLOSE_FLATTEN else trade.exit_type.value
    t = models.ManualTrade(
        trade_id=trade_id, session_id=session_id, source="bot", bot_segment=_segment_of(ap, entry.order_ts),
        entry_time=_unix(trade.entry_ts), exit_time=exit_t, instrument=trade.symbol, side=trade.side.value,
        leg=trade.leg, session=row["session"], trading_day=row["trading_day"],
        size_contracts=int(trade.contracts), entry_price=float(trade.entry_price), exit_price=exit_price,
        sl_price=opt(trade.sl_price), tp_price=opt(trade.tp_price),
        entry_sl_price=opt(trade.sl_price), entry_tp_price=opt(trade.tp_price),
        sl_points=opt(row["sl_points"]), tp_points=opt(row["tp_points"]), rr_planned=opt(row["rr_planned"]),
        exit_type=exit_type,
        pnl_usd=float(trade.realized_pnl), r_multiple=opt(row["r_multiple"]),
        commission_usd=float(trade.commission), mae_points=float(row["mae_points"]), mfe_points=float(row["mfe_points"]),
        mae_r=opt(row["mae_r"]), mfe_r=opt(row["mfe_r"]), bars_held=int(row["bars_held"]),
        trade_key=f"bot:{_unix(trade.entry_ts)}",
        exits=[models.TradeExit(
            time=exit_t, price=exit_price, contracts=int(trade.contracts), pnl_usd=float(trade.realized_pnl),
            commission_usd=float(trade.commission), exit_type=exit_type,
            risk_usd=opt(trade.risk_dollars), mae_points=float(row["mae_points"]),
        )],
    )
    return t.model_dump()


def _journal_new_trades(session_id: str, data: dict, live: _Live) -> int:
    """Append the bot trades the engine has closed since the last call. Returns how many."""
    ap = data["autopilot"]
    stepper = live.stepper
    if len(stepper.portfolio.fills) == live.fills_seen:
        return 0                      # nothing booked since the last look: no trade can have closed
    live.fills_seen = len(stepper.portfolio.fills)
    closed = _closed_trades(stepper, _risk_by_leg(_run_cfg(ap), ap["symbol"]))
    existing = bts._read_trades(session_id)
    have = sum(1 for t in existing if t.get("source") == "bot")
    new = closed[have:]
    if not new:
        return 0
    for trade, entry in new:
        existing.append(_trade_dict(session_id, ap, stepper, trade, entry, trade_id=len(existing) + 1))
    bts._write_trades(session_id, existing)
    return len(new)


def recompute_balance(data: dict, trades: List[dict]) -> float:
    """The account balance with a bot in the picture: the engine portfolio's own balance
    plus the manual trades' realized P&L, so a bot-only session's balance IS the engine's
    (no re-summation). A session without a bot keeps record_trade's running sum."""
    ap = data.get("autopilot")
    if not ap:
        return float(data["account"]["balance"])
    manual = 0.0
    for t in trades:
        if t.get("source", "manual") != "bot":
            manual += float(t["pnl_usd"])
    return float(ap["bot_balance"]) + manual


# ---- the run's stored state ---------------------------------------------------------

def _refresh_block(data: dict, live: _Live, cursor_ts: Optional[pd.Timestamp] = None) -> None:
    ap = data["autopilot"]
    stepper = live.stepper
    spec = _contracts()[ap["symbol"]]
    ap["bot_balance"] = float(stepper.portfolio.balance)
    ap["slippage_ticks"] = int(ap["slippage_ticks"])
    ap["coupling"] = int(ap.get("coupling", 1))
    ap["convention"] = int(ap.get("convention", 1))
    ap["rejections"] = len(stepper.rejections)
    ap["decisions"] = live.decisions.counts()
    last = stepper.equity_log[-1] if stepper.equity_log else None
    ap["daily_locked"] = bool(last.daily_locked) if last else False
    if stepper.last_held_ts is not None:
        # The last bar the engine HOLDS (halt bars included), not the last it traded: the
        # next chunk must start strictly after it.
        ap["processed_to"] = _unix(stepper.last_held_ts)

    pos = stepper.broker.open_positions.get(ap["symbol"])
    if pos is None:
        ap["position"] = None
    else:
        entry = next((f for f in reversed(stepper.portfolio.fills) if f.fill_type is FillType.ENTRY), None)
        mark = float(stepper.frame.loc[last.ts, "close"]) if last else pos.entry_price
        ap["position"] = {
            "instrument": pos.symbol, "side": pos.side.value, "contracts": int(pos.contracts),
            "entry_price": float(pos.entry_price), "entry_time": _unix(pos.entry_ts),
            "sl_price": None if pos.sl_price is None else float(pos.sl_price),
            "tp_price": None if pos.tp_price is None else float(pos.tp_price),
            "leg": (entry.reason.split(":", 1)[0] if entry and entry.reason else None),
            "unrealized_usd": float(pos.unrealized_pnl(mark, spec.point_value)),
        }
    ap["pending"] = [
        {"instrument": o.symbol, "side": o.side.value, "contracts": int(o.contracts), "decided_time": _unix(o.ts),
         "reason": o.reason, "sl_points": o.sl_points, "tp_points": o.tp_points}
        for o in stepper.broker.pending_orders
    ]
    if stepper.finished in ("failed", "passed"):
        ap["status"] = stepper.finished
        if ap["enabled"]:
            ap["enabled"] = False
            if ap["segments"] and ap["segments"][-1]["off_time"] is None:
                ap["segments"][-1]["off_time"] = ap["processed_to"]
    elif ap["status"] not in TERMINAL:
        ap["status"] = "running" if ap["enabled"] else "off"
    micro_weight = float(((data["account"].get("prop_rules") or {}).get("micro_weight")) or 1.0)
    ap["reserved_contracts"] = _reserved(ap) if is_coupled(ap) else 0
    # R2: the same hold-back in the cap's unit (mini-equivalents), which is what the server checks a placement against
    ap["reserved_weight"] = ap["reserved_contracts"] * contract_weight(_contracts()[ap["symbol"]], micro_weight)


def _reserved(ap: dict) -> int:
    """What the manual book may not use (plan B1), in contracts of the bot's instrument: the largest
    position an enabled leg can place while the run is on; the open bot position's size until it closes
    once it is off."""
    if ap["status"] in TERMINAL:
        return 0
    if ap["enabled"]:
        run_cfg = _run_cfg(ap)
        sizes = [leg.contracts for leg in (run_cfg.continuation, run_cfg.mean_reversion) if leg is not None]
        return int(max(sizes)) if sizes else 0
    pos = ap.get("position")
    return int(pos["contracts"]) if pos else 0


def _fail(data: dict, detail: str) -> None:
    ap = data["autopilot"]
    ap["status"] = "error"
    ap["status_detail"] = detail
    ap["enabled"] = False
    if ap["segments"] and ap["segments"][-1]["off_time"] is None:
        ap["segments"][-1]["off_time"] = ap["processed_to"]


# ---- building / rebuilding -------------------------------------------------------------

def _rebuild(session_id: str, data: dict) -> _Live:
    """Replay the stored run: warm-up .. processed_to, attaching a fresh strategy at each
    segment start and detaching (cancelling pending orders) at each end -- exactly what
    the live toggles did. Then check it against the journal."""
    ap = data["autopilot"]
    frame = bar_service.raw_bars(ap["symbol"], bts.data_version_of(data))
    end = _ts(ap["processed_to"])
    start = _ts(ap["warmup_from"])
    first = frame.index.searchsorted(start, side="left")
    log = DecisionLog()
    book = seeds = tracker = None
    if is_coupled(ap):
        # The manual history as it is journaled now: a view of bar t uses only what is stamped
        # before t, so the rebuild sees exactly what the live run saw for every bar it consumed.
        book = _book_for(session_id, data)
        tracker, seeds = _seeded(data, book, _ts(ap["trading_start"]))
    stepper = _new_stepper(data, ap, _ts(ap["trading_start"]), log, book, tracker)

    events: List[Tuple[int, str]] = []
    for i, seg in enumerate(ap["segments"]):
        if i > 0:
            events.append((seg["on_time"], "on"))
        if seg["off_time"] is not None:
            events.append((seg["off_time"], "off"))

    stepper.set_strategy(_new_strategy(ap, log))
    held_to: Optional[pd.Timestamp] = None
    cursor_frame = frame.iloc[first:]
    for t, kind in events:
        te = _ts(t)
        stepper.append(_reveal(cursor_frame, held_to, min(te, end)))
        held_to = min(te, end)
        stepper.run()
        if kind == "off":
            stepper.set_strategy(None)
            log.cancel(stepper.broker.cancel_pending(ap["symbol"]))
        else:
            stepper.set_strategy(_new_strategy(ap, log))
    stepper.append(_reveal(cursor_frame, held_to, end))
    stepper.run()
    if not ap["segments"] or ap["segments"][-1]["off_time"] is not None or ap["status"] in TERMINAL:
        stepper.set_strategy(None)

    live = _Live(stepper, log, fills_seen=len(stepper.portfolio.fills), book=book, seeds=seeds)
    return live


def _verify_rebuilt(session_id: str, data: dict, live: _Live) -> Optional[str]:
    """None when the rebuilt run is exactly what was journaled, else why not."""
    ap = data["autopilot"]
    closed = _closed_trades(live.stepper, _risk_by_leg(_run_cfg(ap), ap["symbol"]))
    saved = [t for t in bts._read_trades(session_id) if t.get("source") == "bot"]
    if len(closed) != len(saved):
        return f"rebuilt {len(closed)} bot trades, {len(saved)} journaled"
    for (trade, _), s in zip(closed, saved):
        got = (_unix(trade.entry_ts), _unix(trade.exit_ts), trade.side.value, int(trade.contracts),
               float(trade.entry_price), float(trade.exit_price), float(trade.realized_pnl))
        want = (s["entry_time"], s["exit_time"], s["side"], s["size_contracts"],
                s["entry_price"], s["exit_price"], s["pnl_usd"])
        if got != want:
            return f"a rebuilt trade differs from the journal ({got} != {want})"
    if float(live.stepper.portfolio.balance) != float(ap["bot_balance"]):
        return "rebuilt balance differs from the stored one"
    return None


def _live_for(session_id: str, data: dict) -> Optional[_Live]:
    """The session's engine, from memory or rebuilt from the stored run. None when the
    run cannot be trusted (then `data` already carries status "error")."""
    ap = data["autopilot"]
    key = _key(session_id)
    live = _LIVE.get(key)
    if live is not None and live.stepper.last_held_ts is not None             and _unix(live.stepper.last_held_ts) == ap["processed_to"]:
        return live
    try:
        live = _rebuild(session_id, data)
    except Exception as e:  # noqa: BLE001 -- a run that cannot be rebuilt must stop, not crash the save
        _fail(data, f"could not rebuild the run: {e}")
        return None
    problem = _verify_rebuilt(session_id, data, live)
    if problem is not None:
        _fail(data, f"the stored run does not rebuild to what was journaled: {problem}")
        return None
    _rewrite_equity(session_id, live)
    if live.book is not None:
        _rewrite_account(session_id, live)
    _rewrite_decisions(session_id, live)
    _LIVE[key] = live
    return live


# ----------------------------------------------------------------------------
# advancing with the cursor
# ----------------------------------------------------------------------------

def has_run(data: dict) -> bool:
    return bool(data.get("autopilot"))


def rewind_floor(data: dict) -> Optional[int]:
    """The earliest cursor a save may carry: the engine has consumed bars up to here,
    and a position it holds could not un-fill."""
    ap = data.get("autopilot")
    return int(ap["processed_to"]) if ap else None


def advance(session_id: str, data: dict, cursor: int) -> int:
    """Feed the engine the bars revealed up to `cursor` (unix seconds) and journal what
    it books. Mutates `data` (the autopilot block, the account balance); the caller
    writes it. Returns the number of new bot trades."""
    ap = data.get("autopilot")
    if not ap or ap["status"] in TERMINAL or cursor <= ap["processed_to"]:
        return 0
    live = _live_for(session_id, data)
    if live is None:
        return 0
    try:
        frame = bar_service.raw_bars(ap["symbol"], bts.data_version_of(data))
        chunk = _reveal(frame, _ts(ap["processed_to"]), _ts(cursor))
        if len(chunk) == 0:
            return 0
        if live.book is not None:
            live.book.refresh(bts._read_trades(session_id), data.get("positions") or [])
        live.stepper.append(chunk)
        live.stepper.run()
        n = _journal_new_trades(session_id, data, live)
        _flush_equity(session_id, live)
        if live.book is not None:
            _flush_account(session_id, live)
        _flush_decisions(session_id, live)
        _refresh_block(data, live)
        if n:
            # The balance moves only when a trade closes (entries carry no commission).
            ap["trades"] = int(ap.get("trades", 0)) + n
            data["account"]["balance"] = recompute_balance(data, bts._read_trades(session_id))
        return n
    except Exception as e:  # noqa: BLE001
        forget(session_id)
        _fail(data, f"the engine stopped: {e}")
        return 0


# ----------------------------------------------------------------------------
# on / off
# ----------------------------------------------------------------------------

def _check_session_can_run(data: dict) -> None:
    if data.get("status") == "archived":
        raise bts.InvalidSessionRequest("Autopilot cannot start on an archived session")
    # No-overnight / no-weekend / no-news used to be refused here. Since G10c the engine
    # enforces them (propbt/engine/restrictions.py) exactly as the sim broker does for a
    # manual position, so the bot is held to the rule instead of being kept off the session.


def _enable(
    session_id: str, data: dict, config_id: Optional[str],
    config_text: Optional[str] = None, config_label: Optional[str] = None,
) -> None:
    _check_session_can_run(data)
    ap = data.get("autopilot")
    cursor = int(data["cursor_time"])

    if ap is not None and ap["status"] in TERMINAL:
        raise bts.InvalidSessionRequest(
            f"this session's Autopilot run has ended ({ap['status']}"
            f"{': ' + ap['status_detail'] if ap.get('status_detail') else ''}); it cannot be switched on again"
        )

    if ap is not None and ap["enabled"]:
        return

    if ap is None:
        if not config_id:
            raise bts.InvalidSessionRequest("choose a strategy config to start Autopilot")
        snap = _snapshot(config_id, config_text if config_text is not None else _config_text(config_id))
        if config_label:
            snap["config_label"] = config_label
        if snap["symbol"] not in data["assets"]:
            raise bts.InvalidSessionRequest(
                f"Autopilot cannot start: this strategy trades {snap['symbol']}, "
                f"which is not one of this session's assets {data['assets']}"
            )
        version = bts.data_version_of(data)
        frame = bar_service.raw_bars(snap["symbol"], version)
        last_open = bar_service.last_bar_time_at_or_before(snap["symbol"], cursor, version)
        if last_open is None:
            raise bts.InvalidSessionRequest("no bars at or before the cursor to start from")
        start = _ts(last_open)
        warm_from = max(frame.index[0], start - pd.Timedelta(days=DEFAULT_WARMUP_DAYS))
        ap = {
            **snap, "enabled": True, "status": "running", "status_detail": None, "daily_locked": False,
            "interrupted": False, "segments": [{"on_time": _unix(start), "off_time": None}],
            "trading_start": _unix(start), "warmup_from": _unix(warm_from), "processed_to": _unix(start),
            "bot_balance": float(data["account"]["starting_balance"]),
            "position": None, "pending": [], "trades": 0, "rejections": 0,
            "slippage_ticks": int(load_execution().slippage_ticks),
            "commission_per_contract": float((data["account"].get("commissions") or {}).get(snap["symbol"], 0.0)),
            "coupling": COUPLING_VERSION, "convention": CONVENTION_VERSION, "reserved_contracts": 0, "reserved_weight": 0.0,
        }
        data["autopilot"] = ap
        try:
            log = DecisionLog()
            # One account: the bot's tracker also watches what the human has done and holds.
            book = _book_for(session_id, data)
            tracker, seeds = _seeded(data, book, start)
            if tracker.failed or tracker.passed:
                raise bts.InvalidSessionRequest(
                    "Autopilot cannot start: this account has already "
                    + (f"failed ({tracker.fail_reason})" if tracker.failed else "reached its target")
                    + " before this point, so there is nothing left for a bot to trade"
                )
            stepper = _new_stepper(data, ap, start, log, book, tracker)
            stepper.set_strategy(_new_strategy(ap, log))
            # warm-up history, then the activation bar itself: it is revealed whole, so the bot may
            # decide on its close (and fill at the next bar's open, when the cursor gets there).
            stepper.append(_reveal(frame.iloc[frame.index.searchsorted(warm_from, side="left"):], None, start))
            stepper.run()
            live = _Live(stepper, log, book=book, seeds=seeds)
            _LIVE[_key(session_id)] = live
            _equity_path(session_id).write_text("", encoding="utf-8")
            _decisions_path(session_id).write_text("", encoding="utf-8")
            _rewrite_account(session_id, live)          # the seeds; the engine's rows are appended below
            _flush_equity(session_id, live)
            _flush_account(session_id, live)
            _flush_decisions(session_id, live)
            n = _journal_new_trades(session_id, data, live)
            _refresh_block(data, live)
            ap["trades"] = n
            data["account"]["balance"] = recompute_balance(data, bts._read_trades(session_id))
        except Exception:
            forget(session_id)
            _equity_path(session_id).unlink(missing_ok=True)
            _account_path(session_id).unlink(missing_ok=True)
            _decisions_path(session_id).unlink(missing_ok=True)
            data.pop("autopilot", None)
            raise
        return

    # switched off earlier: carry on from the engine as it is, with a fresh strategy
    # (its per-session memory of what it already traded is gone -- the run is "interrupted")
    advance(session_id, data, cursor)
    if ap["status"] in TERMINAL:
        raise bts.InvalidSessionRequest(f"Autopilot could not be resumed: {ap.get('status_detail') or ap['status']}")
    if config_id and config_id != ap["config_id"]:
        snap = _snapshot(config_id, _config_text(config_id))
        if snap["symbol"] != ap["symbol"]:
            raise bts.InvalidSessionRequest(
                f"this session's run trades {ap['symbol']}; {config_id}.yaml trades {snap['symbol']}"
            )
        ap.update({k: snap[k] for k in ("config_id", "config_label", "config_hash", "config_yaml")})
    live = _live_for(session_id, data)
    if live is None:
        raise bts.InvalidSessionRequest(f"Autopilot could not be resumed: {ap.get('status_detail')}")
    live.stepper.set_strategy(_new_strategy(ap, live.decisions))
    ap["segments"].append({"on_time": ap["processed_to"], "off_time": None})
    ap["interrupted"] = True
    ap["enabled"] = True
    ap["status"] = "running"
    _refresh_block(data, live)


def _disable(session_id: str, data: dict) -> None:
    ap = data.get("autopilot")
    if ap is None or not ap["enabled"]:
        return
    advance(session_id, data, int(data["cursor_time"]))
    live = _live_for(session_id, data)
    if live is None:
        return
    live.stepper.set_strategy(None)
    live.decisions.cancel(live.stepper.broker.cancel_pending(ap["symbol"]))
    _flush_decisions(session_id, live)
    if ap["segments"] and ap["segments"][-1]["off_time"] is None:
        ap["segments"][-1]["off_time"] = ap["processed_to"]
    ap["enabled"] = False
    ap["status"] = "off"
    _refresh_block(data, live)


@bts._serialised
def set_enabled(session_id: str, req: models.SetAutopilotRequest) -> models.BacktestSessionDetail:
    data = bts._read(session_id)
    if req.enabled:
        _enable(session_id, data, req.config_id)
    else:
        _disable(session_id, data)
    data["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    bts._write(session_id, data)
    return models.BacktestSessionDetail.model_validate(data)


@bts._serialised
def start_with_config(session_id: str, config_id: str, config_text: str, label: str) -> models.BacktestSessionDetail:
    """Switch Autopilot on for a fresh session with an explicit config text (a compare
    variant: a stored config file with a few knobs changed), recorded as `label`.
    Server-side only: the public request carries a config id, never config text."""
    data = bts._read(session_id)
    _enable(session_id, data, config_id, config_text=config_text, config_label=label)
    data["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    bts._write(session_id, data)
    return models.BacktestSessionDetail.model_validate(data)
