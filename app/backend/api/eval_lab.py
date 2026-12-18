"""Eval Lab (#38): strategies, imports, jobs and results, for a future UI. In-sample only: there is no
out-of-sample option here."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

from app.backend import models
from app.backend.services import eval_lab_service as service

router = APIRouter(prefix="/api/eval-lab", tags=["eval-lab"])


def _call(fn, *args):
    try:
        return fn(*args)
    except service.Unavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except service.NotFound as e:
        raise HTTPException(status_code=404, detail=str(e.args[0])) from e
    except service.Conflict as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except service.Refused as e:
        # a refused file's report has the same shape as a stored one, whatever its fill mode left out
        detail = str(e) if e.report is None else {
            "message": str(e), "reconciliation": models.EvalLabReconciliation(**e.report).model_dump()}
        raise HTTPException(status_code=422, detail=detail) from e


@router.get("/strategies", response_model=list[models.EvalLabStrategy])
def get_strategies() -> list:
    return _call(service.strategies)


@router.get("/imports", response_model=list[models.EvalLabImport])
def get_imports() -> list:
    return _call(service.imports)


@router.post("/imports", response_model=models.EvalLabImport)
async def post_import(
    request: Request,
    filename: str,
    timezone: str,
    symbol: str,
    data_version: int = 2,
    bar_minutes: int = Query(1, ge=1, le=240),
    fill_mode: str = Query("auto", pattern="^(auto|bar|level)$"),
    max_trade_points: float | None = Query(None, gt=0),
    min_share_within: float | None = Query(None, gt=0, le=1),
    max_total_share: float | None = Query(None, ge=0, le=1),
) -> dict:
    """The body is the TradingView export itself (XLSX or CSV); `timezone` is the chart's. `fill_mode` is `bar`
    (fills at bar open and close), `level` (fills on the exported levels inside the bar) or `auto`, which reads the
    prices; the mode used is in the response."""
    tolerance = {
        name: value for name, value in (
            ("max_trade_points", max_trade_points), ("min_share_within", min_share_within),
            ("max_total_share", max_total_share),
        ) if value is not None
    }
    content = await request.body()
    return await run_in_threadpool(
        _call, service.import_list, content, filename, timezone, symbol, data_version, bar_minutes, tolerance,
        fill_mode)


@router.delete("/imports/{import_id}", response_model=models.EvalLabImportDeleted)
def delete_import(import_id: str) -> dict:
    """Removes the imported trades and their results. The count of configs tried on it is kept."""
    return _call(service.delete_import, import_id)


@router.post("/jobs/preview", response_model=models.EvalLabPreview)
def post_preview(spec: models.EvalLabSpec) -> dict:
    """What Run would do for this spec: its config count, whether results exist, whether it may start. Starts nothing."""
    return _call(service.preview, spec.model_dump(exclude_none=True))


@router.post("/jobs", response_model=models.EvalLabStarted, status_code=202)
def post_job(spec: models.EvalLabSpec) -> dict:
    return _call(service.start_job, spec.model_dump(exclude_none=True))


@router.get("/jobs", response_model=list[models.EvalLabJob])
def get_jobs() -> list:
    return _call(service.jobs)


@router.get("/jobs/{job_id}", response_model=models.EvalLabJob)
def get_job(job_id: str) -> dict:
    return _call(service.get_job, job_id)


@router.post("/jobs/{job_id}/cancel", response_model=models.EvalLabJob)
def cancel_job(job_id: str) -> dict:
    return _call(service.cancel_job, job_id)


@router.get("/results", response_model=list[models.EvalLabResultLine])
def get_results() -> list:
    return _call(service.results)


@router.get("/results/{job_id}", response_model=models.EvalLabResult)
def get_result(job_id: str) -> dict:
    return _call(service.result_summary, job_id)


@router.get("/results/{job_id}/grid", response_model=list[models.EvalLabGridRow])
def get_grid(job_id: str) -> list:
    return _call(service.grid, job_id)


@router.get("/results/{job_id}/configs/{config_id}", response_model=models.EvalLabConfigDetail)
def get_config(job_id: str, config_id: str) -> dict:
    return _call(service.config_detail, job_id, config_id)


@router.get("/results/{job_id}/configs/{config_id}/sample/{outcome}", response_model=models.EvalLabSample)
async def get_sample(job_id: str, config_id: str, outcome: Literal["passed", "failed"]) -> dict:
    """The config's median passed (or failed) attempt, played again by the engine, end of day. The first call runs the
    engine for a few seconds; the answer is kept in the job's folder."""
    return await run_in_threadpool(_call, service.sample, job_id, config_id, outcome)


@router.get("/ideas", response_model=list[models.EvalLabIdea])
def get_ideas() -> list:
    """The funnel: every idea (propbt/config/ideas.yaml) with the numbers from its latest results."""
    return _call(service.ideas)
