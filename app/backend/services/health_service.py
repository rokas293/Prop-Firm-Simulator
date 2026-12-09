"""`/api/health`: liveness plus build identity plus whether market data is mounted and whether it is the synthetic demo market.

Existence checks only: no data file is opened and nothing here raises. No data is a normal state (the
container image ships without any), so it is reported as `data.present: false`, never as an error.
The data directory path is deliberately not returned.
"""
from __future__ import annotations

import os
from importlib import metadata

from app.backend.services import news_service
from propbt.config import data_dir, load_data_paths
from propbt.data.synthetic import is_synthetic_dir

UNKNOWN = "unknown"
SYMBOLS = ("MNQ", "MES", "ZN")


def app_version() -> str:
    """`PROPBT_VERSION` if set, else the installed `propbt` package version, else "unknown"."""
    env = os.environ.get("PROPBT_VERSION")
    if env:
        return env
    try:
        return metadata.version("propbt")
    except metadata.PackageNotFoundError:
        return UNKNOWN


def git_sha() -> str:
    return os.environ.get("PROPBT_GIT_SHA") or UNKNOWN


def _is_file(path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def data_status() -> dict:
    try:
        paths = load_data_paths()
        root = data_dir()
    except Exception:  # noqa: BLE001 - health must never fail on a broken config
        return {"present": False, "symbols": dict.fromkeys(SYMBOLS, False), "news_events": False}
    symbols = {sym: (sym in paths and _is_file(paths[sym])) for sym in SYMBOLS}
    try:
        news = _is_file(news_service.news_path())
    except Exception:  # noqa: BLE001
        news = False
    present = _is_dir(root) and any(symbols.values())
    return {"present": present, "symbols": symbols, "news_events": news}


def _is_dir(path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def is_demo() -> bool:
    """True when the mounted data is the generator's synthetic market, read from its marker file (never from config)."""
    try:
        return is_synthetic_dir(data_dir())
    except Exception:  # noqa: BLE001 - health must never fail on a broken config
        return False


def health() -> dict:
    return {"status": "ok", "version": app_version(), "git_sha": git_sha(), "demo": is_demo(), "data": data_status()}
