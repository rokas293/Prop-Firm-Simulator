"""`/api/health`: always 200 while the process is up (see services/health_service.py)."""
from __future__ import annotations

from fastapi import APIRouter

from app.backend.services import health_service

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def get_health() -> dict:
    return health_service.health()
