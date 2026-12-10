"""The native A1 against its TradingView screen on one in-sample quarter. Local only: needs the licensed
bars and the export in the data folder (`tv_A1_MNQ.xlsx`, chart timezone Europe/Dublin), neither of which
is ever committed. The full-window report is `python -m propbt.research.a1_tv_compare`.
"""
from __future__ import annotations

import dataclasses

import pytest

from propbt.config import data_dir
from propbt.research.a1_tv_compare import compare
from propbt.strategy.opening_range import load_opening_range_config

pytestmark = pytest.mark.needs_data


def test_the_tv_aligned_port_matches_the_screen():
    export = data_dir() / "tv_A1_MNQ.xlsx"
    if not export.exists():
        pytest.skip(f"no TradingView export at {export}")
    config = dataclasses.replace(load_opening_range_config(), start="2023-01-03", end="2023-05-31")

    result = compare(export, "Europe/Dublin", config=config)

    pair = result["pairs"]["aligned vs TV, outside roll weeks"]
    assert pair["days_both"] > 80
    assert result["expectation_met"], result["report"]
