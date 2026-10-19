"""Run compare (FXR_V2_SPEC.md section 8, G10b): the same session window under 2-4
strategy configs, side by side.

Each run is the offline engine itself (`run_backtest`, the computation G10a proved
identical to an Autopilot run), over the session's own window with the session's own
account rules, commissions and slippage -- nothing is estimated and nothing is
recomputed in the browser. A compared run can be opened as a replay session that
runs the same config under Autopilot, which by that parity reproduces its trades.

The window never extends past the session's cursor: a compare must not reveal what
the replay has not (a session in progress is compared over the bars it has shown).

State: `compare/<id>.json` in the session's folder (the result, without decision
records) and `compare/<id>.<key>.decisions.jsonl` (that run's decision records).
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import math
import uuid
from typing import Dict, List, Optional, Tuple

import pandas as pd
import yaml

from app.backend import models
from app.backend.services import autopilot_service as ap_svc
from app.backend.services import bar_service
from app.backend.services import bt_session_service as bts
from propbt.config import load_execution
from propbt.data.sessions import tag_sessions
from propbt.engine.backtester import run_backtest
from propbt.engine.decisions import DecisionLog
from propbt.reporting import run_bundle as rb
from propbt.reporting.metrics import Trade, compute_stats, pair_trades
from propbt.sim.combine import DEFAULT_WARMUP_DAYS
from propbt.strategy.combined import build_combined_strategy_factory

MIN_VARIANTS = 2
MAX_VARIANTS = 4
MAX_WINDOW_DAYS = 60
MAX_EQUITY_POINTS = 700
KEYS = ("a", "b", "c", "d")

# The knobs a variant may change, as a path into the strategy YAML. Anything else is
# refused rather than ignored, so a typo cannot silently run the baseline twice.
OVERRIDES: Dict[str, Tuple[str, ...]] = {
    "continuation.enabled": ("legs", "continuation", "enabled"),
    "continuation.sl_points": ("legs", "continuation", "risk", "sl_points"),
    "continuation.rr": ("legs", "continuation", "risk", "rr"),
    "continuation.contracts": ("legs", "continuation", "risk", "contracts"),
    "continuation.method": ("legs", "continuation", "direction", "method"),
    "continuation.observation_window_minutes": ("legs", "continuation", "direction", "observation_window_minutes"),
    "mean_reversion.enabled": ("legs", "mean_reversion", "enabled"),
    "mean_reversion.sl_points": ("legs", "mean_reversion", "risk", "sl_points"),
    "mean_reversion.rr": ("legs", "mean_reversion", "risk", "rr"),
    "mean_reversion.contracts": ("legs", "mean_reversion", "risk", "contracts"),
    "mean_reversion.direction_mode": ("legs", "mean_reversion", "direction_mode"),
    "mean_reversion.max_trades_per_session": ("legs", "mean_reversion", "max_trades_per_session"),
    "mean_reversion.threshold_points": ("legs", "mean_reversion", "consolidation", "threshold_points"),
    "mean_reversion.lookback_bars": ("legs", "mean_reversion", "consolidation", "lookback_bars"),
    "mean_reversion.require_volume_confirmation": ("legs", "mean_reversion", "consolidation", "require_volume_confirmation"),
    "mean_reversion.swing_lookback_bars": ("legs", "mean_reversion", "swing", "lookback_bars"),
}


class CompareNotFound(Exception):
    pass


def _compare_dir(session_id: str):
    d = bts._session_dir(session_id) / "compare"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _apply_overrides(base_text: str, overrides: Dict[str, object], config_id: str) -> str:
    raw = yaml.safe_load(base_text)
    if not overrides:
        return base_text
    raw = copy.deepcopy(raw)
    for key, value in overrides.items():
        path = OVERRIDES.get(key)
        if path is None:
            raise bts.InvalidSessionRequest(
                f"unknown setting {key!r}; a compare can change: {', '.join(sorted(OVERRIDES))}")
        node = raw
        for part in path[:-1]:
            nxt = node.get(part)
            if not isinstance(nxt, dict):
                raise bts.InvalidSessionRequest(f"{config_id}.yaml has no `{'.'.join(path[:-1])}` section to change")
            node = nxt
        node[path[-1]] = value
    return yaml.safe_dump(raw, sort_keys=False)


def _window(data: dict, symbol: str, req: models.CompareRequest) -> Tuple[pd.Timestamp, pd.Timestamp, pd.Timestamp]:
    cursor = int(data["cursor_time"])
    start_req = int(req.from_time) if req.from_time is not None else int(data["start_time"])
    end_req = int(req.to_time) if req.to_time is not None else cursor
    if end_req > cursor:
        raise bts.InvalidSessionRequest(
            "the compare window cannot run past the session's cursor: it would show bars the replay has not revealed")
    if start_req < int(data["start_time"]):
        raise bts.InvalidSessionRequest("the compare window cannot start before the session does")
    first = bar_service.last_bar_time_at_or_before(symbol, start_req)
    last = bar_service.last_bar_time_at_or_before(symbol, end_req)
    if first is None or last is None or last <= first:
        raise bts.InvalidSessionRequest(
            "nothing to compare yet: the window needs at least two bars (step the replay forward first)")
    if last - first > MAX_WINDOW_DAYS * 86400:
        raise bts.InvalidSessionRequest(f"the compare window is limited to {MAX_WINDOW_DAYS} days")
    ts = lambda t: pd.Timestamp(t, unit="s", tz="UTC")  # noqa: E731
    return ts(first), ts(last), ts(first) - pd.Timedelta(days=DEFAULT_WARMUP_DAYS)


def _num(v) -> Optional[float]:
    if v is None:
        return None
    v = float(v)
    return None if math.isnan(v) or math.isinf(v) else v


def _thin(points: List[List[float]], limit: int) -> List[List[float]]:
    if len(points) <= limit:
        return points
    step = math.ceil(len(points) / limit)
    out = points[::step]
    if out[-1] is not points[-1]:
        out.append(points[-1])
    return out


def _verdict(combine, has_rules: bool) -> Tuple[str, Optional[str]]:
    if not has_rules:
        return "no_rules", None
    if combine.status == "passed":
        return "passed", None
    if combine.status == "failed":
        return "failed", combine.fail_reason
    return "in_progress", None


def _run_one(
    data: dict, key: str, label: str, config_id: str, text: str,
    start: pd.Timestamp, end: pd.Timestamp, warm_from: pd.Timestamp,
) -> Tuple[models.CompareRun, List[dict]]:
    snap = ap_svc._snapshot(config_id, text)          # refuses unsupported / invalid configs, with the reason
    run_cfg = ap_svc._parsed(text)
    symbol = snap["symbol"]
    if symbol not in data["assets"]:
        raise bts.InvalidSessionRequest(
            f"{config_id}.yaml trades {symbol}, which is not one of this session's assets {data['assets']}")
    frame = bar_service.raw_bars(symbol)
    warm_from = max(frame.index[0], warm_from)
    df = frame.loc[warm_from:end]

    log = DecisionLog()
    strategy = build_combined_strategy_factory(run_cfg, ap_svc._sessions_cfg(), None, recorder=log)()
    prop_cfg = ap_svc.engine_config(data)
    res = run_backtest(
        df, symbol=symbol, strategy=strategy, contracts=ap_svc._contracts(), prop_rules_config=prop_cfg,
        sessions_config=ap_svc._sessions_cfg(), slippage_ticks=int(load_execution().slippage_ticks),
        trading_start_ts=start, decisions=log, news_events=ap_svc.news_events_for(data),
    )
    session_by_ts = tag_sessions(df, ap_svc._sessions_cfg())["session"]
    trades: List[Trade] = pair_trades(res.fills, session_by_ts, ap_svc._risk_by_leg(run_cfg, symbol))

    n = len(trades)
    pnl = [t.realized_pnl for t in trades]
    base = compute_stats(trades)
    gross_win = sum(p for p in pnl if p > 0)
    gross_loss = -sum(p for p in pnl if p < 0)
    peak = float(prop_cfg.start_balance)
    drawdown = 0.0
    for row in res.equity_log:
        peak = max(peak, row.equity)
        drawdown = max(drawdown, peak - row.equity)
    final_balance = float(res.combine.final_balance)

    verdict, detail = _verdict(res.combine, bool(data["account"].get("prop_rules")))
    equity = [[float(ap_svc._unix(r.ts)), float(r.equity)] for r in res.equity_log]
    if equity:
        equity.insert(0, [float(ap_svc._unix(start)), float(prop_cfg.start_balance)])
    run = models.CompareRun(
        key=key, label=label, config_id=config_id, config_hash=snap["config_hash"],
        overrides={}, summary=ap_svc._summary_lines(run_cfg),
        verdict=verdict, verdict_detail=detail,
        stats=models.CompareStats(
            trades=n, wins=sum(1 for p in pnl if p > 0),
            win_rate=_num(base.win_rate), expectancy_usd=_num(base.expectancy_dollars),
            expectancy_r=_num(base.expectancy_r),
            profit_factor=(gross_win / gross_loss) if gross_loss > 0 else None,
            net_pnl_usd=float(sum(pnl)), max_drawdown_usd=float(drawdown), final_balance=final_balance,
            rejections=len(res.rejections), decisions=log.counts(),
        ),
        equity=_thin(equity, MAX_EQUITY_POINTS),
        trades=[models.CompareTrade(
            entry_time=ap_svc._unix(t.entry_ts), exit_time=ap_svc._unix(t.exit_ts), side=t.side.value,
            leg=t.leg, session=t.session, entry_price=float(t.entry_price), exit_price=float(t.exit_price),
            exit_type=t.exit_type.value, pnl_usd=float(t.realized_pnl), r_multiple=_num(t.r_multiple),
        ) for t in trades],
    )
    return run, log.records


def run_compare(session_id: str, req: models.CompareRequest) -> models.CompareResult:
    data = bts._read(session_id)
    if not (MIN_VARIANTS <= len(req.variants) <= MAX_VARIANTS):
        raise bts.InvalidSessionRequest(f"compare {MIN_VARIANTS} to {MAX_VARIANTS} configs (got {len(req.variants)})")
    primary = data["instrument"]
    texts: List[Tuple[models.CompareVariantRequest, str]] = []
    symbol: Optional[str] = None
    for v in req.variants:
        base = ap_svc._config_text(v.config_id)
        text = _apply_overrides(base, v.overrides, v.config_id)
        raw = yaml.safe_load(text)
        _, _, reason = ap_svc._check_config(raw, v.config_id)
        if reason is not None:
            raise bts.InvalidSessionRequest(f"cannot compare: {reason}")
        sym = str(raw["symbol"])
        if symbol is not None and sym != symbol:
            raise bts.InvalidSessionRequest(
                f"all compared configs must trade one instrument (got {symbol} and {sym})")
        symbol = sym
        texts.append((v, text))
    assert symbol is not None
    if symbol not in data["assets"]:
        raise bts.InvalidSessionRequest(
            f"the configs trade {symbol}, which is not one of this session's assets {data['assets']}")
    del primary

    start, end, warm_from = _window(data, symbol, req)
    runs: List[models.CompareRun] = []
    records: Dict[str, List[dict]] = {}
    for i, (v, text) in enumerate(texts):
        key = KEYS[i]
        label = (v.label or "").strip() or f"{v.config_id.replace('_', ' ')}" + (f" ({key.upper()})" if i else "")
        run, recs = _run_one(data, key, label, v.config_id, text, start, end, warm_from)
        run.overrides = dict(v.overrides)
        runs.append(run)
        records[key] = recs

    cid = f"{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:6]}"
    frame = bar_service.raw_bars(symbol)
    result = models.CompareResult(
        id=cid, session_id=session_id, created_at=dt.datetime.now(dt.timezone.utc).isoformat(),
        window=models.CompareWindow(
            symbol=symbol, start=ap_svc._unix(start), end=ap_svc._unix(end),
            warmup_from=ap_svc._unix(max(frame.index[0], warm_from)),
            bars=int(len(frame.loc[start:end])), start_balance=float(data["account"]["starting_balance"]),
        ),
        runs=runs,
        engine_convention=2,    # R1: run_backtest's default convention (v2); older stored results read as 1
    )
    payload = result.model_dump()
    # the exact config text each run used, kept so "open as replay" starts that config
    payload["_texts"] = {KEYS[i]: t for i, (_, t) in enumerate(texts)}
    with bts._WRITE_LOCK:
        d = _compare_dir(session_id)
        (d / f"{cid}.json").write_text(json.dumps(payload), encoding="utf-8")
        for key, recs in records.items():
            (d / f"{cid}.{key}.decisions.jsonl").write_text(
                "".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    return result


def _load(session_id: str, cid: str) -> dict:
    if "/" in cid or "\\" in cid or ".." in cid:
        raise CompareNotFound(cid)
    path = bts._session_dir(session_id) / "compare" / f"{cid}.json"
    if not path.exists():
        raise CompareNotFound(cid)
    return json.loads(path.read_text(encoding="utf-8"))


def list_compares(session_id: str) -> List[models.CompareResult]:
    bts._read(session_id)  # 404 for an unknown session
    d = bts._session_dir(session_id) / "compare"
    if not d.exists():
        return []
    out = []
    for path in sorted(d.glob("*.json"), reverse=True):
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw.pop("_texts", None)
        out.append(models.CompareResult.model_validate(raw))
    return out


def get_compare(session_id: str, cid: str) -> models.CompareResult:
    raw = _load(session_id, cid)
    raw.pop("_texts", None)
    return models.CompareResult.model_validate(raw)


def run_decisions(session_id: str, cid: str, key: str) -> List[models.DecisionRecord]:
    _load(session_id, cid)
    path = bts._session_dir(session_id) / "compare" / f"{cid}.{key}.decisions.jsonl"
    if key not in KEYS or not path.exists():
        raise CompareNotFound(f"{cid}/{key}")
    return [models.DecisionRecord.model_validate(json.loads(l)) for l in path.read_text(encoding="utf-8").splitlines() if l]


@bts._serialised
def open_as_replay(session_id: str, cid: str, key: str) -> models.BacktestSessionDetail:
    """A fresh replay session over the compare's window with this run's config on
    Autopilot: stepping it reproduces the run's trades (G10a parity). The session is
    a clone of the source's account and settings, with the cursor at the window's start."""
    raw = _load(session_id, cid)
    run = next((r for r in raw["runs"] if r["key"] == key), None)
    if run is None:
        raise CompareNotFound(f"{cid}/{key}")
    if run.get("opened_session_id"):
        try:
            return bts.get_session(run["opened_session_id"])
        except bts.SessionNotFound:
            pass  # it was deleted: open a new one
    src = bts._read(session_id)
    acct = src["account"]
    win = raw["window"]
    rules = acct.get("prop_rules")
    req = models.CreateSessionRequest(
        assets=list(src["assets"]), instrument=src["instrument"], name=f"{run['label']} · replay of {src.get('name') or session_id}",
        base_timeframe=src["base_timeframe"], chart_timeframe=src.get("chart_timeframe"), step_size=src.get("step_size"),
        start_time=int(win["start"]), end_date=int(win["end"]),
        starting_balance=float(acct["starting_balance"]),
        risk_per_trade_percent=acct.get("risk_per_trade_percent"), risk_per_trade_usd=acct.get("risk_per_trade_usd"),
        quick_quantity=int(src.get("quick_quantity", 1)),
        commission_per_contract=float(acct.get("commission_per_contract", 1.0)),
        commissions=dict(acct.get("commissions") or {}) or None,
        prop_ruleset=("custom" if rules else None),
        prop_rules=models.PropRules.model_validate(rules) if rules else None,
        checklist=list(src.get("checklist") or []),
    )
    created = bts.create_session(req)
    try:
        detail = ap_svc.start_with_config(created.id, run["config_id"], raw["_texts"][key], run["label"])
    except Exception:
        # a session that could not start its run is not worth keeping around
        import shutil
        shutil.rmtree(bts._session_dir(created.id), ignore_errors=True)
        raise
    run["opened_session_id"] = created.id
    (bts._session_dir(session_id) / "compare" / f"{cid}.json").write_text(json.dumps(raw), encoding="utf-8")
    return detail
