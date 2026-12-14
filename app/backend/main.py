"""FastAPI app (VIZ_SPEC.md section 1). Run with:
    uvicorn app.backend.main:app --reload --port 8000
"""
from __future__ import annotations

from fastapi import FastAPI

from app.backend.api import analytics, autopilot, bars, bt_sessions, compare, compass, daily_risk, drawings, equity, eval_lab, export, health, indicators, monte_carlo, news, pass_lab, runs, sessions, stats, trades
from app.backend.services.health_service import app_version

app = FastAPI(title="propbt viz backend", version=app_version())

app.include_router(health.router)

app.include_router(runs.router)
app.include_router(trades.router)
app.include_router(equity.router)
app.include_router(stats.router)
app.include_router(bars.router)
app.include_router(sessions.router)
app.include_router(daily_risk.router)
app.include_router(indicators.router)
app.include_router(export.router)
app.include_router(compass.router)
app.include_router(monte_carlo.router)
app.include_router(bt_sessions.router)
app.include_router(news.router)
app.include_router(analytics.router)
app.include_router(drawings.router)
app.include_router(autopilot.router)
app.include_router(compare.router)
app.include_router(pass_lab.router)
app.include_router(eval_lab.router)
