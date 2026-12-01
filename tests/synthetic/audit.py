"""Vacuity audit: what did each test actually exercise?

    python -m pytest [app/backend/tests] -p tests.synthetic.plugin -p tests.synthetic.audit --synthetic-market \
        -m needs_data --synthetic-audit=audit.json

A test that compares two empty results, or asserts an empty list, passes on any market. For every test this records
what the engine saw while it ran: every `EngineStepper` created (fills by type, rejections, equity rows, bars) and every
`DecisionLog` (records by kind), and the news events the strategy legs loaded. tests/synthetic/classification.json's
`vacuity` field is derived from this output plus a read of each flagged test.
"""
from __future__ import annotations

import collections
import json

_STEPPERS: list = []
_LOGS: list = []
_NEWS: list = []
_RESULTS: dict = {}


def pytest_addoption(parser):
    parser.getgroup("synthetic market").addoption("--synthetic-audit", default=None, help="write the audit JSON here")


def pytest_configure(config):
    if not config.getoption("--synthetic-audit"):
        return
    from propbt.engine import decisions, stepper
    from propbt.strategy import news_spike

    orig_stepper, orig_log, orig_news = stepper.EngineStepper.__init__, decisions.DecisionLog.__init__, news_spike.load_news_events

    def stepper_init(self, *a, **kw):
        orig_stepper(self, *a, **kw)
        _STEPPERS.append(self)

    def log_init(self, *a, **kw):
        orig_log(self, *a, **kw)
        _LOGS.append(self)

    def news(*a, **kw):
        out = orig_news(*a, **kw)
        _NEWS.append(len(out))
        return out

    stepper.EngineStepper.__init__ = stepper_init
    decisions.DecisionLog.__init__ = log_init
    news_spike.load_news_events = news


def pytest_runtest_setup(item):
    _STEPPERS.clear(), _LOGS.clear(), _NEWS.clear()


def pytest_runtest_teardown(item, nextitem):
    if not item.config.getoption("--synthetic-audit"):
        return
    fills, rej, rows, bars = collections.Counter(), collections.Counter(), 0, 0
    for s in _STEPPERS:
        fills.update(f.fill_type.value for f in s.portfolio.fills)
        rej.update(r.reason for r in s.rejections)
        rows += len(s.equity_log)
        bars += len(getattr(s, "frame", ()))
    kinds = collections.Counter(r["kind"] for log in _LOGS for r in log.records)
    codes = collections.Counter(r["code"] for log in _LOGS for r in log.records)
    _RESULTS[item.nodeid] = {
        "steppers": len(_STEPPERS), "bars": bars, "equity_rows": rows, "fills": dict(fills), "rejections": dict(rej),
        "decision_kinds": dict(kinds), "decision_codes": dict(codes), "news_events_loaded": sum(_NEWS),
    }


def pytest_sessionfinish(session):
    path = session.config.getoption("--synthetic-audit")
    if path:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(_RESULTS, f, indent=1, sort_keys=True)
