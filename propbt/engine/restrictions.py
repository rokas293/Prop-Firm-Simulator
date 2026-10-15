"""Prop-rule restrictions the engine enforces when a rule set enables them
(FXR_V2_SPEC.md section 4 G6 / section 6 G7, section 8 G10c): no overnight
holding, no weekend holding, no news trading.

This is the Python twin of `app/frontend/src/chart/holdingRestrictions.ts` and
`newsWindow.ts`, which the browser's sim broker applies to a manual position.
A bot and a manual trader on one account have to be held to the same rule, so
the arithmetic is the same: ET wall-clock close, flatten at the close of the
bar that reaches it, a close that falls in a data gap applied at the last bar
before it, no entries from the close until the 18:00 ET reopen, and entries
refused when the bar touches a high-impact event's window (edges inclusive).
`tests/fixtures/restrictions_vectors.json` is read by both test suites so the
two implementations cannot drift.

Nothing here reads a bar the caller has not revealed: a close is a function of
the calendar, and the only data it ever touches is the bar being processed and
the one before it.

Off by default. `PropRulesConfig` carries `no_overnight / no_weekend / no_news`
= False for every config the offline research uses, so `holding_rule` and
`news_rule` return None and the engine runs the code it always ran.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
_MAX_SEARCH_DAYS = 9          # matches holdingRestrictions.ts
_REOPEN_HOUR = 18             # globex reopen, 18:00 ET (propbt/config/sessions.yaml)

REASON_AFTER_CLOSE = "after_close"
REASON_NEWS_WINDOW = "news_window"


# ---------------------------------------------------------------------------
# holding (no overnight / no weekend)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HoldingRule:
    no_overnight: bool
    no_weekend: bool
    close_minutes: int        # ET minutes since midnight
    close_label: str          # "16:10"


def parse_close_time(hhmm: str) -> Optional[int]:
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", hhmm or "")
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def holding_rule(no_overnight: bool, no_weekend: bool, close_time: Optional[str]) -> Optional[HoldingRule]:
    """None when the rule set restricts neither (nothing to enforce) or has no usable close."""
    if not (no_overnight or no_weekend) or close_time is None:
        return None
    minutes = parse_close_time(close_time)
    if minutes is None:
        return None
    return HoldingRule(no_overnight, no_weekend, minutes, close_time)


def _applies(rule: HoldingRule, weekday: int) -> bool:
    """Does a close apply on this ET weekday (Monday = 0)?"""
    if rule.no_overnight:
        return weekday <= 4          # Monday to Friday
    return weekday == 4              # weekend only: the Friday close


def _et_wall(date: dt.date, hour: int, minute: int) -> pd.Timestamp:
    return pd.Timestamp(year=date.year, month=date.month, day=date.day, hour=hour, minute=minute, tz=ET).tz_convert("UTC")


def _close_on(rule: HoldingRule, date: dt.date) -> pd.Timestamp:
    return _et_wall(date, rule.close_minutes // 60, rule.close_minutes % 60)


def _et_date(ts: pd.Timestamp) -> dt.date:
    return ts.tz_convert(ET).date()


def next_close_after(rule: HoldingRule, t: pd.Timestamp) -> Optional[pd.Timestamp]:
    """The first close instant strictly after `t`, or None within the search window."""
    start = _et_date(t)
    for d in range(_MAX_SEARCH_DAYS):
        date = start + dt.timedelta(days=d)
        f = _close_on(rule, date)
        if f > t and _applies(rule, date.weekday()):
            return f
    return None


def last_close_at_or_before(rule: HoldingRule, t: pd.Timestamp) -> Optional[pd.Timestamp]:
    start = _et_date(t)
    for d in range(_MAX_SEARCH_DAYS):
        date = start - dt.timedelta(days=d)
        f = _close_on(rule, date)
        if f <= t and _applies(rule, date.weekday()):
            return f
    return None


def next_reopen_after(t: pd.Timestamp) -> pd.Timestamp:
    """The first 18:00 ET strictly after `t`."""
    start = _et_date(t)
    for d in range(_MAX_SEARCH_DAYS):
        f = _et_wall(start + dt.timedelta(days=d), _REOPEN_HOUR, 0)
        if f > t:
            return f
    raise AssertionError("unreachable: an 18:00 ET exists within nine days of any instant")


def holding_refusal(rule: HoldingRule, at: pd.Timestamp) -> bool:
    """Is a NEW position refused at this instant: from a close to the next reopen?"""
    last = last_close_at_or_before(rule, at)
    return last is not None and at < next_reopen_after(last)


# ---------------------------------------------------------------------------
# news
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class NewsRule:
    window_seconds: int
    events: np.ndarray        # sorted UTC event instants, int64 seconds

    def in_window(self, t: pd.Timestamp) -> bool:
        """Is `t` within `window` of a high-impact event (edges inclusive)?"""
        if len(self.events) == 0:
            return False
        s = int(t.value // 1_000_000_000)
        i = int(np.searchsorted(self.events, s))
        for j in (i - 1, i):
            if 0 <= j < len(self.events) and abs(int(self.events[j]) - s) <= self.window_seconds:
                return True
        return False


def news_rule(no_news: bool, window_minutes: int, events: Optional[Sequence[pd.Timestamp]]) -> Optional[NewsRule]:
    """None when the rule is off or no calendar was supplied (a caller that has none
    cannot enforce it; the server always supplies the same file the chart shows)."""
    if not no_news or events is None:
        return None
    secs = np.sort(np.array([int(pd.Timestamp(e).value // 1_000_000_000) for e in events], dtype=np.int64))
    return NewsRule(window_seconds=int(window_minutes) * 60, events=secs)


# ---------------------------------------------------------------------------
# what the engine holds
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Restrictions:
    holding: Optional[HoldingRule] = None
    news: Optional[NewsRule] = None

    @property
    def any(self) -> bool:
        return self.holding is not None or self.news is not None

    def entry_refusal(self, bar_open: pd.Timestamp) -> Optional[str]:
        """Why an entry that fills on the bar opening at `bar_open` is refused, or None.

        Holding: not from a close until the reopen (judged at the bar's open, so
        the bar that ENDS at the close can still be entered and is flattened at
        its own close). News: refused when the bar's open or its close is inside
        a window, the same predicate the chart and the server apply."""
        if self.holding is not None and holding_refusal(self.holding, bar_open):
            return REASON_AFTER_CLOSE
        if self.news is not None and (
            self.news.in_window(bar_open) or self.news.in_window(bar_open + pd.Timedelta(seconds=60))
        ):
            return REASON_NEWS_WINDOW
        return None


NO_RESTRICTIONS = Restrictions()


def restrictions_for(cfg, news_events: Optional[Sequence[pd.Timestamp]] = None) -> Restrictions:
    """What a `PropRulesConfig` asks the engine to enforce. `news_events` is the
    high-impact calendar (UTC instants); without it a no-news rule cannot be applied."""
    return Restrictions(
        holding=holding_rule(cfg.no_overnight, cfg.no_weekend, cfg.close_time),
        news=news_rule(cfg.no_news, cfg.news_window_minutes, news_events),
    )
