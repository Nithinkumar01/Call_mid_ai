"""QA scorecards and evaluations (Module 8: QA-01 to QA-09)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_dispatcher, get_principal, get_request_meta
from app.api.v1.routes.calls import calls_service
from app.core.principal import Principal
from app.schemas.call import CallDetail
from app.schemas.common import Page, PageParams
from app.schemas.qa import (
    EvaluationListItem,
    EvaluationListParams,
    EvaluationResponse,
    FinalizeRequest,
    OverrideRequest,
    ReopenRequest,
    TemplateInput,
    TemplateResponse,
)
from app.services.audit import RequestMeta
from app.services.calls import CallService
from app.services.qa.reviews import EvaluationService
from app.services.qa.templates import TemplateService
from app.workers.dispatch import TaskDispatcher

router = APIRouter(tags=["qa"])


async def templates_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(get_principal),
) -> TemplateService:
    return TemplateService(session, meta, principal)  # each method checks its permission


async def evaluations_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(get_principal),
) -> EvaluationService:
    return EvaluationService(session, meta, principal)


# --- scorecards -------------------------------------------------------------------------
@router.get("/qa/templates", response_model=list[TemplateResponse])
async def list_templates(
    status_: Literal["active", "archived"] | None = Query(None, alias="status"),
    service: TemplateService = Depends(templates_service),
) -> list[TemplateResponse]:
    return await service.list(status_)


@router.post("/qa/templates", response_model=TemplateResponse, status_code=status.HTTP_201_CREATED)
async def create_template(
    body: TemplateInput, service: TemplateService = Depends(templates_service)
) -> TemplateResponse:
    return await service.create(body)


@router.get("/qa/templates/{template_id}", response_model=TemplateResponse)
async def get_template(
    template_id: uuid.UUID, service: TemplateService = Depends(templates_service)
) -> TemplateResponse:
    return await service.get(template_id)


@router.put("/qa/templates/{template_id}", response_model=TemplateResponse)
async def update_template(
    template_id: uuid.UUID,
    body: TemplateInput,
    service: TemplateService = Depends(templates_service),
) -> TemplateResponse:
    """Saves a new version; evaluations already made keep the version they used."""
    return await service.update(template_id, body)


@router.post("/qa/templates/{template_id}/default", response_model=TemplateResponse)
async def set_default_template(
    template_id: uuid.UUID, service: TemplateService = Depends(templates_service)
) -> TemplateResponse:
    return await service.set_default(template_id)


@router.post("/qa/templates/{template_id}/archive", response_model=TemplateResponse)
async def archive_template(
    template_id: uuid.UUID, service: TemplateService = Depends(templates_service)
) -> TemplateResponse:
    return await service.archive(template_id)


@router.post("/qa/templates/{template_id}/unarchive", response_model=TemplateResponse)
async def unarchive_template(
    template_id: uuid.UUID, service: TemplateService = Depends(templates_service)
) -> TemplateResponse:
    return await service.unarchive(template_id)


# --- evaluations ------------------------------------------------------------------------
@router.get("/evaluations", response_model=Page[EvaluationListItem])
async def list_evaluations(
    filters: EvaluationListParams = Depends(),
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    service: EvaluationService = Depends(evaluations_service),
) -> Page[EvaluationListItem]:
    result = await service.list(filters, PageParams(page=page, page_size=page_size))
    return Page(
        items=result.items, total=result.total, page=result.page, page_size=result.page_size
    )


@router.get("/evaluations/{evaluation_id}", response_model=EvaluationResponse)
async def get_evaluation(
    evaluation_id: uuid.UUID, service: EvaluationService = Depends(evaluations_service)
) -> EvaluationResponse:
    return await service.get(evaluation_id)


@router.post(
    "/evaluations/{evaluation_id}/scores/{criterion_key}/override",
    response_model=EvaluationResponse,
)
async def override_score(
    evaluation_id: uuid.UUID,
    criterion_key: str,
    body: OverrideRequest,
    service: EvaluationService = Depends(evaluations_service),
) -> EvaluationResponse:
    return await service.override(evaluation_id, criterion_key, body)


@router.post("/evaluations/{evaluation_id}/finalize", response_model=EvaluationResponse)
async def finalize_evaluation(
    evaluation_id: uuid.UUID,
    body: FinalizeRequest,
    service: EvaluationService = Depends(evaluations_service),
) -> EvaluationResponse:
    return await service.finalize(evaluation_id, body)


@router.post("/evaluations/{evaluation_id}/reopen", response_model=EvaluationResponse)
async def reopen_evaluation(
    evaluation_id: uuid.UUID,
    body: ReopenRequest,
    service: EvaluationService = Depends(evaluations_service),
) -> EvaluationResponse:
    return await service.reopen(evaluation_id, body)


@router.get("/calls/{call_id}/evaluation", response_model=EvaluationResponse)
async def call_evaluation(
    call_id: uuid.UUID, service: EvaluationService = Depends(evaluations_service)
) -> EvaluationResponse:
    """The call's QA evaluation: an AI-generated assessment until a reviewer finalizes it."""
    return await service.for_call(call_id)


@router.post("/calls/{call_id}/evaluation/retry", response_model=CallDetail)
async def reevaluate_call(
    call_id: uuid.UUID,
    background: BackgroundTasks,
    service: CallService = Depends(calls_service),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> CallDetail:
    detail, job = await service.reevaluate(call_id)
    background.add_task(dispatcher.job, job)
    return detail
