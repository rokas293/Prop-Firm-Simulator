"""E2 Pass Lab dashboard (docs/experiments/E2_prereg.md section 7). Read-only over one results file."""
from __future__ import annotations

from typing import List, Literal, Optional

from fastapi import APIRouter, HTTPException, Query

from app.backend import models
from app.backend.services import pass_lab_service as service

router = APIRouter(prefix="/api/pass-lab", tags=["pass-lab"])


def _translate(e: Exception) -> HTTPException:
    if isinstance(e, service.SampleRerunDisabled):
        return HTTPException(status_code=409, detail=str(e))
    if isinstance(e, service.ResultsUnreadable):
        return HTTPException(status_code=500, detail=str(e))
    return HTTPException(status_code=404, detail=str(e))


_NOT_FOUND = (service.ResultsUnavailable, service.ResultsUnreadable, service.UnknownInstrument, service.UnknownConfig)


@router.get("/status", response_model=models.PassLabStatus)
def get_status() -> dict:
    try:
        return service.status()
    except service.ResultsUnreadable as e:
        raise _translate(e)


@router.get("/instruments/{symbol}/grid", response_model=List[models.PassLabGridRow])
def get_grid(symbol: str) -> list:
    try:
        return service.grid(symbol)
    except _NOT_FOUND as e:
        raise _translate(e)


@router.get("/instruments/{symbol}/top10", response_model=models.PassLabTop10)
def get_top10(symbol: str) -> dict:
    try:
        return service.top10(symbol)
    except _NOT_FOUND as e:
        raise _translate(e)


@router.get("/instruments/{symbol}/configs/{config_id}", response_model=models.PassLabConfigDetail)
def get_config(symbol: str, config_id: str, account_cost: Optional[float] = Query(default=None, gt=0)) -> dict:
    try:
        return service.config_detail(symbol, config_id, account_cost)
    except _NOT_FOUND as e:
        raise _translate(e)


@router.post("/instruments/{symbol}/configs/{config_id}/samples/{outcome}", response_model=models.PassLabSampleJob)
def post_sample(symbol: str, config_id: str, outcome: Literal["passed", "failed"]) -> dict:
    """Refused with 409 while replay is off: synthetic results have no real attempt behind them."""
    try:
        return service.request_sample(symbol, config_id, outcome)
    except (*_NOT_FOUND, service.SampleUnavailable, service.SampleRerunDisabled) as e:
        raise _translate(e)
