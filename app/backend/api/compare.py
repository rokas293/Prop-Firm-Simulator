"""Run compare (FXR_V2_SPEC.md section 8, G10b): one session window, 2-4 strategy
configs, run offline by the engine, with each run openable as a replay session."""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, HTTPException

from app.backend import models
from app.backend.services import bt_session_service, compare_service

router = APIRouter(prefix="/api/bt-sessions/{session_id}/compare", tags=["compare"])


def _translate(e: Exception) -> HTTPException:
    if isinstance(e, (bt_session_service.SessionNotFound, compare_service.CompareNotFound)):
        return HTTPException(status_code=404, detail=str(e))
    return HTTPException(status_code=400, detail=str(e))


@router.post("/estimate", response_model=models.CompareEstimate)
def estimate_compare(session_id: str, req: models.CompareRequest) -> models.CompareEstimate:
    try:
        return compare_service.estimate_compare(session_id, req)
    except (bt_session_service.SessionNotFound, bt_session_service.InvalidSessionRequest) as e:
        raise _translate(e)


@router.post("", response_model=models.CompareJob)
def start_compare(session_id: str, req: models.CompareRequest) -> models.CompareJob:
    """Starts the compare in the background and returns its job; poll `/jobs/{id}` for progress."""
    try:
        return compare_service.start_compare(session_id, req)
    except (bt_session_service.SessionNotFound, bt_session_service.InvalidSessionRequest) as e:
        raise _translate(e)


@router.get("/jobs", response_model=List[models.CompareJob])
def list_jobs(session_id: str) -> List[models.CompareJob]:
    try:
        bt_session_service._read(session_id)
        return compare_service.list_jobs(session_id)
    except bt_session_service.SessionNotFound as e:
        raise _translate(e)


@router.get("/jobs/{job_id}", response_model=models.CompareJob)
def get_job(session_id: str, job_id: str) -> models.CompareJob:
    try:
        return compare_service.get_job(session_id, job_id)
    except (bt_session_service.SessionNotFound, compare_service.CompareNotFound) as e:
        raise _translate(e)


@router.post("/jobs/{job_id}/cancel", response_model=models.CompareJob)
def cancel_job(session_id: str, job_id: str) -> models.CompareJob:
    try:
        return compare_service.cancel_job(session_id, job_id)
    except (bt_session_service.SessionNotFound, compare_service.CompareNotFound) as e:
        raise _translate(e)


@router.get("", response_model=List[models.CompareResult])
def list_compares(session_id: str) -> List[models.CompareResult]:
    try:
        return compare_service.list_compares(session_id)
    except bt_session_service.SessionNotFound as e:
        raise _translate(e)


@router.get("/{compare_id}", response_model=models.CompareResult)
def get_compare(session_id: str, compare_id: str) -> models.CompareResult:
    try:
        return compare_service.get_compare(session_id, compare_id)
    except (bt_session_service.SessionNotFound, compare_service.CompareNotFound) as e:
        raise _translate(e)


@router.get("/{compare_id}/runs/{key}/decisions", response_model=List[models.DecisionRecord])
def run_decisions(session_id: str, compare_id: str, key: str) -> List[models.DecisionRecord]:
    try:
        return compare_service.run_decisions(session_id, compare_id, key)
    except (bt_session_service.SessionNotFound, compare_service.CompareNotFound) as e:
        raise _translate(e)


@router.post("/{compare_id}/runs/{key}/replay", response_model=models.BacktestSessionDetail)
def open_as_replay(session_id: str, compare_id: str, key: str) -> models.BacktestSessionDetail:
    try:
        return compare_service.open_as_replay(session_id, compare_id, key)
    except (bt_session_service.SessionNotFound, bt_session_service.InvalidSessionRequest,
            compare_service.CompareNotFound) as e:
        raise _translate(e)
