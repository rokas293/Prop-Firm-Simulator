"""CLI entry point. `python run.py --help` for commands."""
from __future__ import annotations

import dataclasses
import datetime as dt
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import typer
import yaml

from propbt.config import ContractSpec, load_contracts, load_execution, load_prop_rules, load_sessions
from propbt.data.loader import compute_integrity_report, estimate_roll_days, load_ohlcv
from propbt.data.versions import default_version, roll_schedule
from propbt.data.sessions import fair_value, session_anchor_utc, session_windows, tag_sessions
from propbt.engine.backtester import BacktestResult, run_backtest
from propbt.reporting.metrics import BacktestSummary, Trade, compute_stats, pair_trades, summarize
from propbt.reporting.run_bundle import DEFAULT_RUNS_DIR, write_run_bundle
from propbt.research.a1 import run_a1
from propbt.research.pass_lab.guard import OOS_FIRST_TRADING_DAY, load_in_sample
from propbt.sim.config import load_evaluate_config
from propbt.sim.walk_forward import run_walk_forward
from propbt.strategy.combined import build_combined_strategy_factory
from propbt.strategy.news_spike import NewsSpikeConfig, load_news_spike_config
from propbt.strategy.opening_range import DEFAULT_CONFIG_PATH as DEFAULT_A1_CONFIG
from propbt.strategy.opening_range import N_FREE_PARAMETERS, load_opening_range_config
from propbt.strategy.session_open import SessionOpenRunConfig, load_session_open_config

app = typer.Typer(add_completion=False)

DATA_VERSION_OPTION = typer.Option(
    None, "--data-version", help="1 or 2 (propbt/data/versions.py); default: data.yaml's default_version",
)


@app.callback()
def _main() -> None:
    """propbt CLI. Run a subcommand, e.g. `inspect`."""


@app.command()
def inspect(
    symbol: str = typer.Option(..., "--symbol", help="MES, MNQ, or ZN"),
    date: str = typer.Option(..., "--date", help="Trading day, YYYY-MM-DD (America/New_York)"),
) -> None:
    """Print a trading day's session anchors, fair values, and a scoped
    data-integrity summary (gaps, duplicate timestamps, roll flags)."""
    contracts = load_contracts()
    sessions_cfg = load_sessions()
    if symbol not in contracts:
        typer.echo(f"Unknown symbol {symbol!r}. Known: {sorted(contracts)}")
        raise typer.Exit(code=1)

    target_day = dt.date.fromisoformat(date)
    df = load_ohlcv(symbol)

    spec = contracts[symbol]
    typer.echo(f"=== {symbol} -- trading day {target_day} ===")
    typer.echo(f"Contract spec: point_value=${spec.point_value}, tick_size={spec.tick_size}, "
               f"tick_value=${spec.tick_value}, micro={spec.is_micro}")

    typer.echo("\n--- Sessions & fair value ---")
    windows = session_windows(target_day, sessions_cfg)
    for name in sorted(sessions_cfg.anchors, key=lambda n: session_anchor_utc(target_day, n, sessions_cfg)):
        anchor_utc = session_anchor_utc(target_day, name, sessions_cfg)
        anchor_ny = anchor_utc.tz_convert(sessions_cfg.timezone)
        win_start, win_end = windows[name]
        fv = fair_value(df, anchor_utc)
        if fv is None:
            typer.echo(f"  {name:14s} anchor {anchor_ny} (UTC {anchor_utc})  -- no prior data")
            continue
        fv_ts, fv_close = fv
        typer.echo(
            f"  {name:14s} anchor {anchor_ny} (UTC {anchor_utc})\n"
            f"  {'':14s} fair value = {fv_close} (bar @ {fv_ts}, NY {fv_ts.tz_convert(sessions_cfg.timezone)})\n"
            f"  {'':14s} window     = {win_start} -> {win_end}"
        )

    typer.echo("\n--- Data integrity (this trading day only) ---")
    day_start = min(w[0] for w in windows.values())
    day_end = max(w[1] for w in windows.values())
    day_df = df.loc[(df.index >= day_start) & (df.index < day_end)]
    report = compute_integrity_report(day_df, symbol=symbol)
    typer.echo(f"  bars: {report.n_rows}")
    typer.echo(f"  duplicate timestamps: {report.n_duplicate_timestamps}")
    typer.echo(f"  monotonic: {report.is_monotonic}")
    typer.echo(
        f"  gaps: total={report.gaps.total} maintenance_halt={report.gaps.maintenance_halt} "
        f"weekend_holiday={report.gaps.weekend_holiday} other={report.gaps.other}"
    )
    if report.gaps.other > 0:
        typer.echo(f"    other gaps:\n{report.gaps.other_gaps.to_string()}")
    nulls = {k: v for k, v in report.n_nulls.items() if v > 0}
    typer.echo(f"  nulls: {nulls if nulls else 'none'}")
    typer.echo(
        f"  ohlc anomalies: high<low={report.n_bad_high_low} "
        f"high<max(o,c)={report.n_bad_high_open_close} low>min(o,c)={report.n_bad_low_open_close}"
    )

    typer.echo("\n--- Roll flags (ESTIMATED -- calendar heuristic, not ground truth) ---")
    roll_days = estimate_roll_days(df)
    nearby = [r for r in roll_days if abs((r.date() - target_day).days) <= 5]
    if nearby:
        typer.echo(f"  within 5 days of an estimated roll date: {[r.date().isoformat() for r in nearby]}")
    else:
        typer.echo("  no estimated roll date within 5 days")


@dataclass
class ConfiguredBacktest:
    config_path: str
    symbol: str
    run_cfg: SessionOpenRunConfig
    news_cfg: Optional[NewsSpikeConfig]
    contracts: dict
    spec: ContractSpec
    sessions_cfg: object
    exec_cfg: object
    prop_cfg: object
    sliced_df: object
    data_version: int
    result: BacktestResult
    trades: List[Trade]
    summary: BacktestSummary


def _run_configured_backtest(config: str, data_version: Optional[int] = None) -> ConfiguredBacktest:
    """Shared by `backtest` and `review`: load config, run the backtest,
    pair trades, and summarize. Raises typer.Exit on bad config/data."""
    run_cfg = load_session_open_config(config)
    news_cfg = load_news_spike_config(config)
    symbol = run_cfg.symbol

    contracts = load_contracts()
    if symbol not in contracts:
        typer.echo(f"Unknown symbol {symbol!r}. Known: {sorted(contracts)}")
        raise typer.Exit(code=1)
    if run_cfg.continuation is None and run_cfg.mean_reversion is None and news_cfg is None:
        typer.echo("No legs enabled in config -- nothing to run")
        raise typer.Exit(code=1)

    prop_cfg = load_prop_rules()
    sessions_cfg = load_sessions()
    exec_cfg = load_execution()

    data_version = data_version if data_version is not None else default_version()
    df = load_ohlcv(symbol, data_version=data_version)
    sliced = df.loc[run_cfg.start: run_cfg.end]
    if len(sliced) == 0:
        typer.echo(f"No data in range {run_cfg.start} -> {run_cfg.end}")
        raise typer.Exit(code=1)

    session_by_ts = tag_sessions(sliced, sessions_cfg)["session"]

    strategy = build_combined_strategy_factory(
        run_cfg, sessions_cfg, news_cfg, news_start=run_cfg.start, news_end=run_cfg.end,
    )()

    result = run_backtest(
        sliced, symbol=symbol, strategy=strategy, contracts=contracts,
        prop_rules_config=prop_cfg, sessions_config=sessions_cfg, slippage_ticks=exec_cfg.slippage_ticks,
        roll_schedule=roll_schedule(symbol, data_version),
    )

    spec = contracts[symbol]
    risk_dollars_by_leg = {}
    if run_cfg.continuation is not None:
        cc = run_cfg.continuation
        risk_dollars_by_leg["continuation"] = cc.sl_points * spec.point_value * cc.contracts
    if run_cfg.mean_reversion is not None:
        mc = run_cfg.mean_reversion
        risk_dollars_by_leg["mean_reversion"] = mc.sl_points * spec.point_value * mc.contracts
    if news_cfg is not None and news_cfg.continuation is not None:
        nc = news_cfg.continuation
        risk_dollars_by_leg["news_continuation"] = nc.sl_points * spec.point_value * nc.contracts
    if news_cfg is not None and news_cfg.mean_reversion is not None:
        nm = news_cfg.mean_reversion
        risk_dollars_by_leg["news_mean_reversion"] = nm.sl_points * spec.point_value * nm.contracts

    trades = pair_trades(result.fills, session_by_ts, risk_dollars_by_leg)
    summary = summarize(trades, result.combine)

    return ConfiguredBacktest(
        config_path=config, symbol=symbol, run_cfg=run_cfg, news_cfg=news_cfg, contracts=contracts,
        spec=spec, sessions_cfg=sessions_cfg, exec_cfg=exec_cfg, prop_cfg=prop_cfg, sliced_df=sliced,
        data_version=data_version,
        result=result, trades=trades, summary=summary,
    )


@app.command()
def backtest(
    config: str = typer.Option(..., "--config", help="Path to a strategy run config, e.g. propbt/config/strategy.yaml"),
    data_version: Optional[int] = DATA_VERSION_OPTION,
) -> None:
    """Run whichever legs are enabled in the config -- session-open
    (continuation and/or mean-reversion) and/or news-spike (continuation
    and/or mean-reversion around high-impact events) -- over the configured
    date range and print trade count, win rate, expectancy ($ and R),
    per-session and per-leg breakdowns, and the Topstep Combine result."""
    cb = _run_configured_backtest(config, data_version)
    run_cfg, news_cfg, result, trades, summary = cb.run_cfg, cb.news_cfg, cb.result, cb.trades, cb.summary
    symbol, exec_cfg = cb.symbol, cb.exec_cfg

    typer.echo(f"=== Session-open + news-spike backtest: {symbol}  {run_cfg.start} -> {run_cfg.end} ===")
    typer.echo(f"config: {config}")
    typer.echo(f"data version: {cb.data_version}")
    if run_cfg.continuation is not None:
        cc = run_cfg.continuation
        typer.echo(
            f"continuation:       sessions={list(cc.sessions)} method={cc.direction_method} "
            f"window={cc.observation_window_minutes}min sl={cc.sl_points}pt rr={cc.rr} "
            f"(tp={cc.tp_points}pt) contracts={cc.contracts}"
        )
    if run_cfg.mean_reversion is not None:
        mc = run_cfg.mean_reversion
        typer.echo(
            f"mean_reversion:     sessions={list(mc.sessions)} mode={mc.direction_mode} "
            f"max_trades={mc.max_trades_per_session} compression={mc.compression_method}"
            f"({mc.compression_lookback_bars}bars<={mc.compression_threshold_points}pt) "
            f"swing_w={mc.swing_lookback_bars} sl={mc.sl_points}pt rr={mc.rr} "
            f"(tp={mc.tp_points}pt) contracts={mc.contracts}"
        )
    if news_cfg is not None:
        typer.echo(
            f"news:               events={news_cfg.events_path.name} "
            f"high_impact_only={news_cfg.high_impact_only} impact_values={list(news_cfg.impact_values)} "
            f"window={news_cfg.event_window_minutes}min"
        )
        if news_cfg.continuation is not None:
            nc = news_cfg.continuation
            typer.echo(
                f"  news_continuation:   method={nc.direction_method} window={nc.observation_window_minutes}min "
                f"sl={nc.sl_points}pt rr={nc.rr} (tp={nc.tp_points}pt) contracts={nc.contracts}"
            )
        if news_cfg.mean_reversion is not None:
            nm = news_cfg.mean_reversion
            typer.echo(
                f"  news_mean_reversion: mode={nm.direction_mode} max_trades={nm.max_trades_per_event} "
                f"compression={nm.compression_method}({nm.compression_lookback_bars}bars<={nm.compression_threshold_points}pt) "
                f"swing_w={nm.swing_lookback_bars} sl={nm.sl_points}pt rr={nm.rr} "
                f"(tp={nm.tp_points}pt) contracts={nm.contracts}"
            )
    typer.echo(f"slippage={exec_cfg.slippage_ticks}ticks")

    o = summary.overall
    typer.echo("\n--- Overall ---")
    typer.echo(f"  trades: {o.n_trades}")
    if o.n_trades:
        typer.echo(f"  win rate: {o.win_rate:.1%}")
        typer.echo(f"  expectancy: ${o.expectancy_dollars:,.2f}  ({o.expectancy_r:.3f}R)")
    else:
        typer.echo("  win rate / expectancy: n/a (no trades)")

    typer.echo("\n--- Per-leg ---")
    if summary.by_leg:
        for name, s in summary.by_leg.items():
            typer.echo(
                f"  {name:16s} trades={s.n_trades:4d}  win_rate={s.win_rate:.1%}  "
                f"expectancy=${s.expectancy_dollars:,.2f} ({s.expectancy_r:.3f}R)"
            )
    else:
        typer.echo("  (no trades)")

    typer.echo("\n--- Per-session ---")
    if summary.by_session:
        for name, s in summary.by_session.items():
            typer.echo(
                f"  {name:8s} trades={s.n_trades:4d}  win_rate={s.win_rate:.1%}  "
                f"expectancy=${s.expectancy_dollars:,.2f} ({s.expectancy_r:.3f}R)"
            )
    else:
        typer.echo("  (no trades)")

    c = result.combine
    typer.echo("\n--- Topstep Combine result ---")
    typer.echo(f"  status: {c.status.upper()}" + (f"  reason={c.fail_reason}" if c.fail_reason else ""))
    typer.echo(f"  target_hit={c.target_hit}  consistency_passed={c.consistency_passed}")
    typer.echo(f"  final_balance=${c.final_balance:,.2f}")
    typer.echo(f"  trading days simulated: {len(c.day_logs)}")
    typer.echo(f"  order rejections: {len(result.rejections)}")


@app.command()
def review(
    config: str = typer.Option(..., "--config", help="Path to a strategy run config, e.g. propbt/config/strategy.yaml"),
    evaluate_config: str = typer.Option(
        "propbt/config/evaluate.yaml", "--evaluate-config",
        help="Only used to source is_oos_split_date for meta.json; missing/unreadable is fine",
    ),
    runs_dir: str = typer.Option(str(DEFAULT_RUNS_DIR), "--runs-dir", help="Where to write runs/<run_id>/"),
    data_version: Optional[int] = DATA_VERSION_OPTION,
) -> None:
    """Run the same backtest as `backtest`, then write a run bundle
    (runs/<run_id>/meta.json, trades.parquet, equity.parquet, stats.json)
    for the viz app (VIZ_SPEC.md) to read -- no HTML, no recomputation on
    the read side, the engine's own numbers all the way through."""
    cb = _run_configured_backtest(config, data_version)
    typer.echo(f"backtest: {cb.symbol}  {cb.run_cfg.start} -> {cb.run_cfg.end}  ({len(cb.trades)} trades)")

    is_oos_split_date = None
    try:
        is_oos_split_date = load_evaluate_config(evaluate_config).walk_forward.out_of_sample_start
    except Exception:
        pass  # best-effort only; a run bundle is still valid without it

    meta = write_run_bundle(
        cb.result, cb.trades, cb.sliced_df, cb.symbol, cb.sessions_cfg, cb.prop_cfg,
        config_path=config, run_cfg=cb.run_cfg, news_cfg=cb.news_cfg,
        is_oos_split_date=is_oos_split_date, runs_dir=runs_dir, data_version=cb.data_version,
    )
    typer.echo(f"run bundle written to: {Path(runs_dir) / meta.run_id}")
    typer.echo(f"run_id: {meta.run_id}")
    typer.echo(f"result: {'PASSED' if meta.result.passed else 'failed (' + str(meta.result.fail_reason) + ')'}")
    typer.echo("open it in the viz app (see app/README or run `npm run dev`)")


@app.command()
def a1(
    config: str = typer.Option(str(DEFAULT_A1_CONFIG), "--config", help="An opening_range_breakout config"),
    target_r: Optional[float] = typer.Option(
        None, "--target-r", help="Override target_r. Log a new target in EXPERIMENT_LOG.md before running it",
    ),
    runs_dir: str = typer.Option(str(DEFAULT_RUNS_DIR), "--runs-dir", help="Where to write runs/<run_id>/"),
    data_version: Optional[int] = DATA_VERSION_OPTION,
) -> None:
    """Run A1, the opening-range breakout, under the Topstep rules on IN-SAMPLE bars and write a run
    bundle. One Combine attempt from the start date: it ends when the Combine passes or fails."""
    cfg = load_opening_range_config(config)
    if target_r is not None:
        cfg = dataclasses.replace(cfg, target_r=target_r)

    data_version = data_version if data_version is not None else default_version()
    sliced = load_in_sample(cfg.symbol, data_version=data_version).loc[cfg.start: cfg.end]
    if len(sliced) == 0:
        typer.echo(f"No in-sample data in range {cfg.start} -> {cfg.end}")
        raise typer.Exit(code=1)
    run = run_a1(sliced, cfg, roll_schedule=roll_schedule(cfg.symbol, data_version))

    # The bundle hashes what actually ran (an override included), not the file it started from.
    with tempfile.TemporaryDirectory() as tmp:
        effective = Path(tmp) / "strategy_a1.yaml"
        effective.write_text(yaml.safe_dump(dataclasses.asdict(cfg)), encoding="utf-8", newline="\n")
        meta = write_run_bundle(
            run.result, run.trades, sliced, cfg.symbol, load_sessions(), run.prop_rules,
            config_path=effective, run_cfg=cfg, is_oos_split_date=OOS_FIRST_TRADING_DAY.isoformat(),
            runs_dir=runs_dir, config_name=f"a1_orb_{cfg.target_r:g}R", params_count=N_FREE_PARAMETERS,
            data_version=data_version,
        )

    c, o = run.result.combine, compute_stats(run.trades)
    typer.echo(f"=== A1 opening-range breakout: {cfg.symbol}, target {cfg.target_r:g}R, flat {cfg.flat_by} ET ===")
    typer.echo(f"  combine: {c.status.upper()}" + (f"  reason={c.fail_reason}" if c.fail_reason else ""))
    typer.echo(f"  trading days: {len(c.day_logs)}   final balance: ${c.final_balance:,.2f}   data version: {data_version}")
    if o.n_trades:
        typer.echo(f"  trades: {o.n_trades}  win rate: {o.win_rate:.1%}  "
                   f"expectancy: ${o.expectancy_dollars:,.2f} ({o.expectancy_r:.3f}R)")
    else:
        typer.echo("  trades: 0")
    typer.echo(f"run_id: {meta.run_id}  ({Path(runs_dir) / meta.run_id})")


def _format_mc(mc, label: str) -> List[str]:
    lines = [f"--- {label} ---"]
    lines.append(f"  attempts: {mc.n_attempts}   passed: {mc.n_passed}   failed: {mc.n_failed}   incomplete: {mc.n_incomplete}")
    lines.append(f"  PASS RATE: {mc.pass_rate:.1%}   (of resolved attempts only: {mc.resolved_pass_rate:.1%})")
    if mc.days_to_pass:
        d = sorted(mc.days_to_pass)
        median = d[len(d) // 2]
        lines.append(f"  days-to-pass: min={min(d)} median={median} max={max(d)}  (n={len(d)})")
    else:
        lines.append("  days-to-pass: n/a (no passed attempts)")
    if mc.fail_reasons:
        reasons = ", ".join(f"{k}={v}" for k, v in mc.fail_reasons.items())
        lines.append(f"  fail reasons: {reasons}")
    return lines


PLOTS_MISSING = (
    "`evaluate` saves plots and needs matplotlib, which is not installed. It is the optional `plots` extra:\n"
    "  uv sync --frozen --extra plots    (add your other --extra flags too: uv removes the extras you leave out)\n"
    "  pip install -e \".[plots]\"\n"
    "Nothing was run."
)


def _load_plot_saver():
    """`save_evaluation_plots`, or exit with instructions when matplotlib (the `plots` extra) is missing."""
    try:
        from propbt.reporting.plots import save_evaluation_plots
    except ModuleNotFoundError as exc:
        if (exc.name or "").partition(".")[0] != "matplotlib":
            raise
        typer.echo(PLOTS_MISSING, err=True)
        raise typer.Exit(code=1) from exc
    return save_evaluation_plots


@app.command()
def evaluate(
    config: str = typer.Option(..., "--config", help="Path to an evaluate config, e.g. propbt/config/evaluate.yaml"),
    data_version: Optional[int] = DATA_VERSION_OPTION,
) -> None:
    """Monte Carlo + walk-forward evaluation (CLAUDE.md sections 6-7): a
    small in-sample parameter grid, robust-neighbor selection (not just
    best-single-point), then ONE evaluation of the selected config on the
    out-of-sample holdout -- which is always the headline number, printed
    clearly separated from (and after) the in-sample result it was chosen
    from. Commissions, slippage, and no-look-ahead are structurally always
    on (see engine/broker.py, engine/backtester.py) -- there is no "clean"
    mode to accidentally report instead."""
    # Checked first: a missing library must not surface only after the out-of-sample run has been spent.
    save_evaluation_plots = _load_plot_saver()
    eval_cfg = load_evaluate_config(config)
    run_cfg = load_session_open_config(eval_cfg.strategy_config_path)
    news_cfg = load_news_spike_config(eval_cfg.strategy_config_path)
    symbol = run_cfg.symbol

    contracts = load_contracts()
    if symbol not in contracts:
        typer.echo(f"Unknown symbol {symbol!r}. Known: {sorted(contracts)}")
        raise typer.Exit(code=1)

    prop_cfg = load_prop_rules()
    sessions_cfg = load_sessions()
    exec_cfg = load_execution()
    wf_cfg = eval_cfg.walk_forward
    mc_cfg = eval_cfg.monte_carlo

    data_version = data_version if data_version is not None else default_version()
    # The walk-forward runner takes no roll schedule: under a rule set that is flat every day nothing can be
    # held across a contract switch. Refuse the combination in which that would not be true.
    if data_version != 1 and not prop_cfg.no_overnight:
        typer.echo("evaluate on data version 2 needs a rule set that is flat every day")
        raise typer.Exit(code=1)
    df = load_ohlcv(symbol, data_version=data_version)

    typer.echo(f"=== Evaluate: {symbol} ===")
    typer.echo(f"data version: {data_version}")
    typer.echo(f"strategy config: {eval_cfg.strategy_config_path}")
    typer.echo(f"in-sample:     {run_cfg.start} -> {run_cfg.end}")
    typer.echo(f"out-of-sample: {wf_cfg.out_of_sample_start} -> {wf_cfg.out_of_sample_end}  (never used for tuning)")
    typer.echo(
        f"frictions: commissions={dict(prop_cfg.commissions)}  slippage={exec_cfg.slippage_ticks} ticks  "
        f"no-look-ahead=structural (always on) -- CLAUDE.md section 7"
    )
    typer.echo(
        f"monte carlo: method={mc_cfg.method} stride_days={mc_cfg.stride_days} warmup_days={mc_cfg.warmup_days} "
        f"max_calendar_days={mc_cfg.max_calendar_days}"
    )
    typer.echo(
        f"grid: {wf_cfg.param_grid}  ({wf_cfg.n_attempts_per_grid_point} attempts/point in-sample, "
        f"{wf_cfg.n_attempts_out_of_sample} attempts out-of-sample)"
    )

    result = run_walk_forward(
        base_run_config=run_cfg, param_grid=wf_cfg.param_grid, df=df, symbol=symbol,
        contracts=contracts, prop_rules_config=prop_cfg, sessions_config=sessions_cfg,
        out_of_sample_start=wf_cfg.out_of_sample_start, out_of_sample_end=wf_cfg.out_of_sample_end,
        news_config=news_cfg, n_attempts_per_grid_point=wf_cfg.n_attempts_per_grid_point,
        n_attempts_out_of_sample=wf_cfg.n_attempts_out_of_sample, sample_method=mc_cfg.method,
        stride_days=mc_cfg.stride_days, seed=mc_cfg.seed, slippage_ticks=exec_cfg.slippage_ticks,
        warmup_days=mc_cfg.warmup_days, max_calendar_days=mc_cfg.max_calendar_days,
    )

    typer.echo("\n--- In-sample parameter grid (robust-neighbor scoring, CLAUDE.md section 7) ---")
    for point in result.grid:
        marker = " <== selected" if point.overrides == result.selected_overrides else ""
        typer.echo(
            f"  {point.overrides}  pass_rate={point.monte_carlo.pass_rate:.1%}  "
            f"robustness_score={point.robustness_score:.1%}{marker}"
        )

    typer.echo(f"\nselected config: {result.selected_overrides}")
    typer.echo(f"free parameters: {result.n_free_parameters}   in-sample trades backing it: {result.n_in_sample_trades}")
    if result.parameter_budget_warning:
        typer.echo(f"WARNING: {result.parameter_budget_warning}")

    typer.echo("")
    for line in _format_mc(result.in_sample, "IN-SAMPLE (selection basis -- not the headline number)"):
        typer.echo(line)
    typer.echo("")
    for line in _format_mc(result.out_of_sample, "OUT-OF-SAMPLE (HEADLINE NUMBER)"):
        typer.echo(line)

    representative_curve = None
    if result.out_of_sample.attempts:
        representative_curve = max(result.out_of_sample.attempts, key=lambda a: len(a.equity_curve)).equity_curve
    saved = save_evaluation_plots(
        result.in_sample, result.out_of_sample, eval_cfg.plots_dir,
        representative_equity_curve=representative_curve, start_balance=prop_cfg.start_balance,
    )
    typer.echo(f"\nplots saved to: {eval_cfg.plots_dir}")
    for p in saved:
        typer.echo(f"  {p.name}")


if __name__ == "__main__":
    app()
