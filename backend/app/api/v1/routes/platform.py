"""Platform super-admin endpoints (ORG-04, ORG-06, PLT-01, PLT-02, BIL-04)."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_db,
    get_dispatcher,
    get_request_meta,
    get_settings_dep,
    get_storage,
    require,
    scoped_service,
)
from app.core.config import Settings
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.storage.base import ObjectStorage
from app.schemas.billing import ChangeSubscriptionRequest, PlatformJob, PlatformJobPage
from app.schemas.common import Page, PageParams
from app.schemas.platform import (
    PlatformOrganizationListParams,
    PlatformOrganizationResponse,
    SuspendOrganizationRequest,
)
from app.services.audit import RequestMeta
from app.services.platform import PlatformOrganizationService, to_response
from app.services.platform_jobs import PlatformJobService
from app.workers.dispatch import TaskDispatcher

router = APIRouter(prefix="/platform", tags=["platform"])

manager = scoped_service(PlatformOrganizationService, P.PLATFORM_ORGS_MANAGE)


@router.get("/organizations", response_model=Page[PlatformOrganizationResponse])
async def list_organizations(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    filters: PlatformOrganizationListParams = Depends(),
    service: PlatformOrganizationService = Depends(manager),
) -> Page[PlatformOrganizationResponse]:
    result = await service.list(PageParams(page=page, page_size=page_size), filters)
    return Page[PlatformOrganizationResponse](
        items=[to_response(r) for r in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
    )


@router.get("/organizations/{organization_id}", response_model=PlatformOrganizationResponse)
async def get_organization(
    organization_id: uuid.UUID, service: PlatformOrganizationService = Depends(manager)
) -> PlatformOrganizationResponse:
    return to_response(await service.get(organization_id))


@router.post(
    "/organizations/{organization_id}/suspend", response_model=PlatformOrganizationResponse
)
async def suspend_organization(
    organization_id: uuid.UUID,
    body: SuspendOrganizationRequest,
    service: PlatformOrganizationService = Depends(manager),
) -> PlatformOrganizationResponse:
    """Block sign-in and end all sessions immediately. Data is kept."""
    return to_response(await service.suspend(organization_id, body.reason))


@router.post(
    "/organizations/{organization_id}/reactivate", response_model=PlatformOrganizationResponse
)
async def reactivate_organization(
    organization_id: uuid.UUID, service: PlatformOrganizationService = Depends(manager)
) -> PlatformOrganizationResponse:
    return to_response(await service.reactivate(organization_id))


@router.put(
    "/organizations/{organization_id}/subscription", response_model=PlatformOrganizationResponse
)
async def change_subscription(
    organization_id: uuid.UUID,
    body: ChangeSubscriptionRequest,
    service: PlatformOrganizationService = Depends(manager),
) -> PlatformOrganizationResponse:
    """BIL-04: set the plan and status (manual invoicing; no payment is taken here)."""
    return to_response(
        await service.change_subscription(
            organization_id,
            plan_code=body.plan_code,
            status=body.status,
            period_end=body.period_end,
            trial_ends_at=body.trial_ends_at,
            reason=body.reason,
        )
    )


async def jobs_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(require(P.PLATFORM_JOBS_MANAGE)),
    storage: ObjectStorage = Depends(get_storage),
    settings: Settings = Depends(get_settings_dep),
) -> PlatformJobService:
    return PlatformJobService(session, meta, principal, storage, settings)


@router.get("/jobs", response_model=PlatformJobPage)
async def list_jobs(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    status: Literal["pending", "running", "succeeded", "failed"] | None = None,
    kind: Literal["validate_recording", "transcribe_call", "analyze_call", "evaluate_call"]
    | None = None,
    organization_id: uuid.UUID | None = None,
    service: PlatformJobService = Depends(jobs_service),
) -> PlatformJobPage:
    """PLT-02: processing jobs across organizations (filter by status), with the error
    class and whether a retry is possible. No call content."""
    result, summary = await service.list(
        PageParams(page=page, page_size=page_size),
        status=status,
        kind=kind,
        organization_id=organization_id,
    )
    return PlatformJobPage(
        items=[PlatformJob.model_validate(r, from_attributes=True) for r in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        failed_by_error=summary,
    )


@router.post("/jobs/{job_id}/retry", status_code=202)
async def retry_job(
    job_id: uuid.UUID,
    background: BackgroundTasks,
    service: PlatformJobService = Depends(jobs_service),
    dispatcher: TaskDispatcher = Depends(get_dispatcher),
) -> dict[str, str]:
    """Start the failed step again for the call's organization (audited)."""
    ref = await service.retry(job_id)
    background.add_task(dispatcher.job, ref)
    return {"job_id": str(ref.job_id)}
