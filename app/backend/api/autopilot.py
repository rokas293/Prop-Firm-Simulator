"""Autopilot (FXR_V2_SPEC.md section 8, G10a): which strategy configs can run, and
switching it on/off for a session. The bot itself advances with the cursor
(PATCH /api/bt-sessions/{id}/cursor), not through its own polling endpoint."""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, HTTPException

from app.backend import models
from app.backend.services import autopilot_service, bt_session_service

router = APIRouter(tags=["autopilot"])


@router.get("/api/autopilot/configs", response_model=List[models.AutopilotConfigInfo])
def list_configs() -> List[models.AutopilotConfigInfo]:
    return autopilot_service.list_configs()


@router.post("/api/bt-sessions/{session_id}/autopilot", response_model=models.BacktestSessionDetail)
def set_autopilot(session_id: str, req: models.SetAutopilotRequest) -> models.BacktestSessionDetail:
    try:
        return autopilot_service.set_enabled(session_id, req)
    except bt_session_service.SessionNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except bt_session_service.InvalidSessionRequest as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/bt-sessions/{session_id}/decisions", response_model=models.SessionDecisions)
def get_decisions(session_id: str, brief: bool = False) -> models.SessionDecisions:
    """The strategy's decision records (entries, skips, exits) up to the session's cursor.
    `brief` leaves out each record's inputs; fetch one in full below."""
    try:
        data = bt_session_service._read(session_id)
    except bt_session_service.SessionNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    return autopilot_service.session_decisions(session_id, data, brief=brief)


@router.get("/api/bt-sessions/{session_id}/decisions/{decision_id}", response_model=models.DecisionRecord)
def get_decision(session_id: str, decision_id: str) -> models.DecisionRecord:
    try:
        data = bt_session_service._read(session_id)
    except bt_session_service.SessionNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    rec = autopilot_service.decision_record(session_id, data, decision_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"no decision {decision_id!r} at or before this session's cursor")
    return rec
