"""Calls and recording uploads (Module 5: REC-01 to REC-08, REC-10)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_db,
    get_dispatcher,
    get_principal,
    get_rate_limiter,
    get_request_meta,
    get_settings_dep,
    get_storage,
)
from app.core.config import Settings
from app.core.principal import Principal
from app.core.rate_limit import UPLOAD_START_PER_USER, RateLimiter
from app.integrations.storage.base import ObjectStorage
from app.schemas.call import (
    CallDetail,
    CallListParams,
    CallSummary,
    InsightResponse,
    PlaybackResponse,
    TranscriptResponse,
    UploadCreateRequest,
    UploadOptionsResponse,
    UploadTicket,
)
from app.schemas.common import Page, PageParams
from app.services.audit import RequestMeta
from app.services.calls import CallService
from app.workers.dispatch import TaskDispatcher

router = APIRouter(prefix="/calls", tags=["calls"])


async def calls_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(get_principal),
    storage: ObjectStorage = Depends(get_storage),
    settings: Settings = Depends(get_settings_dep),
) -> CallService:
    # Each method checks its own permission (calls:read, calls:upload, recordings:play, ...).
    return CallService(session, meta, principal, storage, settings)


@router.get("/upload-options", response_model=UploadOptionsResponse)
async def upload_options(service: CallService = Depends(calls_service)) -> UploadOptionsResponse:
    return await service.upload_options()


@router.post("/uploads", response_model=UploadTicket, status_code=status.HTTP_201_CREATED)
async def create_upload(
    body: UploadCreateRequest,
    service: CallService = Depends(calls_service),
    principal: Principal = Depends(get_principal),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> UploadTicket:
    await limiter.hit(UPLOAD_START_PER_USER, str(principal.user_id))
    return await service.create_upload(body)


@router.post("/{call_id}/upload/complete", response_model=CallDetail)
async def complete_upload(
    call_id: uuid.UUID,
    background: BackgroundTasks,
    service: CallService = Depends(calls_service),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> CallDetail:
    detail, job = await service.complete_upload(call_id)
    if job is not None:
        background.add_task(dispatcher.job, job)  # after the transaction has committed
    return detail


@router.post("/{call_id}/upload/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_upload(
    call_id: uuid.UUID, service: CallService = Depends(calls_service)
) -> Response:
    await service.cancel_upload(call_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("", response_model=Page[CallSummary])
async def list_calls(
    filters: CallListParams = Depends(),
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    service: CallService = Depends(calls_service),
) -> Page[CallSummary]:
    result = await service.list(filters, PageParams(page=page, page_size=page_size))
    return Page(
        items=result.items, total=result.total, page=result.page, page_size=result.page_size
    )


@router.get("/{call_id}", response_model=CallDetail)
async def get_call(call_id: uuid.UUID, service: CallService = Depends(calls_service)) -> CallDetail:
    return await service.get(call_id)


@router.post("/{call_id}/recording/playback", response_model=PlaybackResponse)
async def playback(
    call_id: uuid.UUID, response: Response, service: CallService = Depends(calls_service)
) -> PlaybackResponse:
    # POST, not GET: issuing a URL is an audited action and must never be cached or prefetched.
    response.headers["Cache-Control"] = "no-store"
    return await service.playback(call_id)


@router.delete("/{call_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_call(
    call_id: uuid.UUID, service: CallService = Depends(calls_service)
) -> Response:
    await service.delete(call_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{call_id}/transcript", response_model=TranscriptResponse)
async def get_transcript(
    call_id: uuid.UUID, service: CallService = Depends(calls_service)
) -> TranscriptResponse:
    return await service.transcript(call_id)


@router.post("/{call_id}/transcription/retry", response_model=CallDetail)
async def reprocess(
    call_id: uuid.UUID,
    background: BackgroundTasks,
    service: CallService = Depends(calls_service),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> CallDetail:
    detail, job = await service.reprocess(call_id)
    background.add_task(dispatcher.job, job)
    return detail


@router.get("/{call_id}/insights", response_model=InsightResponse)
async def get_insights(
    call_id: uuid.UUID, service: CallService = Depends(calls_service)
) -> InsightResponse:
    """The AI analysis of the call: an AI-generated assessment with verified evidence only."""
    return await service.insights(call_id)


@router.post("/{call_id}/analysis/retry", response_model=CallDetail)
async def reanalyze(
    call_id: uuid.UUID,
    background: BackgroundTasks,
    service: CallService = Depends(calls_service),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> CallDetail:
    """Run AI analysis again; the new result replaces the old one."""
    detail, job = await service.reanalyze(call_id)
    background.add_task(dispatcher.job, job)
    return detail
