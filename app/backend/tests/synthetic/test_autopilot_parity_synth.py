"""Autopilot-vs-offline parity on the synthetic market: the port of the one parity test that is data-lucky.

`test_the_engine_is_deciding_on_closes_and_filling_at_the_next_open` asserts `fill.price != close of the decision
bar` for every entry. That holds on the licensed window only because no fill there happens to land exactly on the
decision close (an open one slippage tick away from the prior close does, and bars open a tick off the close all
the time). The convention under test is `fill == next bar's open + slippage`; that stays asserted for EVERY entry,
and the inequality stays asserted for every entry where it can discriminate (next open + slippage differs from the
decision close), with at least one such entry required so the check is not vacuous. The other ten parity tests
(and the two the static read expected to need a seed) pass unchanged on synthetic bars; the plugin runs them.
"""
from __future__ import annotations

import pandas as pd
import pytest

from app.backend.tests.test_autopilot_parity import SYMBOL, api, reopen, run_and_compare  # noqa: F401
from propbt.config import load_contracts, load_execution

pytestmark = pytest.mark.synthetic


def test_the_engine_is_deciding_on_closes_and_filling_at_the_next_open(api, mnq):  # noqa: F811
    start = reopen("2023-03-07")
    _, ref = run_and_compare(api, mnq, start, start + pd.Timedelta(hours=8), "5min")
    entries = [f for f in ref.result.fills if f.fill_type.value == "entry"]
    assert len(entries) >= 2
    discriminating = 0
    for fill in entries:
        decided = mnq.index.get_loc(fill.order_ts)
        assert fill.ts == mnq.index[decided + 1]
        slip = load_execution().slippage_ticks * load_contracts()[SYMBOL].tick_size * fill.side.sign
        next_open_plus_slip = float(mnq["open"].iloc[decided + 1]) + slip
        assert fill.price == next_open_plus_slip
        if next_open_plus_slip != float(mnq["close"].iloc[decided]):
            discriminating += 1
            assert fill.price != float(mnq["close"].iloc[decided])
    assert discriminating >= 1
