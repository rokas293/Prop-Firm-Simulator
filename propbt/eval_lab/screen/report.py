"""The screen's numbers, its verdict, and the text that goes into EXPERIMENT_LOG.md.

Pure functions of a list of trade results: no engine, no files. The kill rules come from the idea's block, so they are
the ones logged before the run.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

import numpy as np
import numpy.typing as npt

from propbt.eval_lab.screen.idea import Idea, Kill, result_heading

BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 20261221
SURVIVES = "SURVIVES THE SCREEN"
KILLED = "KILLED"


@dataclasses.dataclass(frozen=True)
class YearRow:
    year: int
    trades: int
    net: float
    pf: float | None
    win_rate: float


@dataclasses.dataclass(frozen=True)
class Result:
    trades: int
    net: float
    pf: float | None              # None when nothing was lost
    win_rate: float
    average_win: float
    average_loss: float
    expectancy: float
    expectancy_ci: tuple[float, float]
    max_drawdown: float           # of the closed-trade P&L curve, in trade order
    by_year: list[YearRow]
    best_year: int | None
    best_year_share: float | None   # None unless net profit is positive
    reasons: list[str]
    verdict: str                  # KILLED or SURVIVES

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def profit_factor(pnl: npt.NDArray[np.float64]) -> float | None:
    lost = float(-pnl[pnl < 0].sum())
    return float(pnl[pnl > 0].sum() / lost) if lost > 0 else None


def bootstrap_ci(pnl: npt.NDArray[np.float64], resamples: int = BOOTSTRAP_RESAMPLES, seed: int = BOOTSTRAP_SEED) -> tuple[float, float]:
    """95% interval of the mean trade, resampling trades with replacement (the screen takes one trade a day at most,
    so trades are close to independent)."""
    if len(pnl) == 0:
        return (float("nan"), float("nan"))
    rng = np.random.default_rng(seed)
    means = pnl[rng.integers(0, len(pnl), size=(resamples, len(pnl)))].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return float(low), float(high)


def max_drawdown(pnl: npt.NDArray[np.float64]) -> float:
    if len(pnl) == 0:
        return 0.0
    curve = np.concatenate([[0.0], np.cumsum(pnl)])
    return float((np.maximum.accumulate(curve) - curve).max())


def evaluate(pnl: npt.NDArray[np.float64], years: list[int], kill: Kill) -> Result:
    """`pnl`: net P&L per trade in trade order; `years`: the calendar year of each trade's entry."""
    n = len(pnl)
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    year_array = np.array(years, dtype=int)
    by_year = [
        YearRow(int(y), int((year_array == y).sum()), float(pnl[year_array == y].sum()),
                profit_factor(pnl[year_array == y]), float((pnl[year_array == y] > 0).mean()))
        for y in sorted(set(years))
    ]
    net = float(pnl.sum())
    best = max(by_year, key=lambda row: row.net) if by_year else None
    share = best.net / net if best is not None and net > 0 else None
    pf = profit_factor(pnl)
    reasons: list[str] = []
    if n < kill.min_trades:
        reasons.append(f"{n} trades, fewer than {kill.min_trades}")
    if pf is not None and pf < kill.min_pf:
        reasons.append(f"profit factor {pf:.3f} is below {kill.min_pf:g}")
    if share is not None and share > kill.max_best_year_share:
        assert best is not None
        reasons.append(f"{best.year} carries {share:.1%} of the net profit, more than {kill.max_best_year_share:.0%}")
    return Result(
        trades=n, net=net, pf=pf, win_rate=float((pnl > 0).mean()) if n else float("nan"),
        average_win=float(wins.mean()) if len(wins) else 0.0, average_loss=float(losses.mean()) if len(losses) else 0.0,
        expectancy=float(pnl.mean()) if n else float("nan"), expectancy_ci=bootstrap_ci(pnl),
        max_drawdown=max_drawdown(pnl), by_year=by_year, best_year=best.year if best else None,
        best_year_share=share, reasons=reasons, verdict=KILLED if reasons else SURVIVES,
    )


def _money(value: float) -> str:
    return f"-${-value:,.0f}" if value < 0 else f"${value:,.0f}"


def _pf(value: float | None) -> str:
    return "no losses" if value is None else f"{value:.3f}"


def markdown(
    idea: Idea, instrument: str, result: Result, *, today: dt.date, strategy_hash: str, committed_at: str,
    first_trade: dt.date | None, last_trade: dt.date | None,
) -> str:
    """The subsection appended under the idea's entry."""
    cross = idea.purpose == "cross-check"
    low, high = result.expectancy_ci
    verdict = (f"**{result.verdict}**" if not result.reasons else f"**{result.verdict}**: " + "; ".join(result.reasons))
    lines = [
        f"{result_heading(idea.id, instrument)}{today.isoformat()}" + (" (cross-check)" if cross else ""),
        (f"- **Run:** the native engine, 1 contract, data version {idea.data_version}, in-sample only"
         f" ({first_trade} to {last_trade}), loss limits and target off (not a Combine), the engine's costs."
         f" Strategy hash `{strategy_hash}` (the block's), block committed at `{committed_at}`."),
        (f"- **Verdict by the rules in the block** (at least {idea.kill.min_trades} trades, profit factor at least"
         f" {idea.kill.min_pf:g}, no year over {idea.kill.max_best_year_share:.0%} of net profit): {verdict}."),
    ]
    if cross:
        lines.append(
            f"- **Purpose is cross-check:** this does not change {idea.id}'s stage-1 verdict; it tests the screen"
            " against the earlier result."
        )
    else:
        lines.append(
            "- A survivor is not an edge: it is an idea allowed into the Eval Lab."
            if not result.reasons else f"- **{idea.id} is killed by its pre-registered rule.**"
        )
    lines.append(
        f"- **Numbers:** {result.trades} trades, profit factor **{_pf(result.pf)}**, net {_money(result.net)},"
        f" win rate {result.win_rate:.1%}, average win {_money(result.average_win)} / average loss"
        f" {_money(result.average_loss)}, expectancy {_money(result.expectancy)} per trade (bootstrap 95% CI"
        f" {_money(low)} to {_money(high)}), max closed-trade drawdown {_money(result.max_drawdown)}."
    )
    if result.best_year is not None:
        share = ("net profit is not positive" if result.best_year_share is None
                 else f"{result.best_year_share:.1%} of net profit")
        lines.append(f"- **Best year:** {result.best_year}, {share}.")
    lines += ["", "| Year | Trades | Net | PF | Win rate |", "|---|---|---|---|---|"]
    lines += [f"| {r.year} | {r.trades} | {_money(r.net)} | {_pf(r.pf)} | {r.win_rate:.1%} |" for r in result.by_year]
    return "\n".join(lines)
