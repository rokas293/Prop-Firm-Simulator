"""Fixtures for tests that run on the synthetic market (propbt/data/synthetic.py).

`synthetic_env` points PROPBT_DATA_DIR at the generated market for the duration of a module (and empties the
process caches that remember bars, before and after), so these tests behave the same with or without the
licensed data on the machine, and in whatever order the suite runs.
"""
from __future__ import annotations

import pandas as pd
import pytest

from propbt.data.loader import load_ohlcv
from tests.synthetic.support import use_synthetic_data


@pytest.fixture(scope="module")
def synthetic_env():
    with use_synthetic_data() as directory:
        yield directory


@pytest.fixture(scope="module")
def mnq(synthetic_env) -> pd.DataFrame:
    return load_ohlcv("MNQ")


@pytest.fixture(scope="module")
def mes(synthetic_env) -> pd.DataFrame:
    return load_ohlcv("MES")
