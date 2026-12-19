"""Platform super-admin endpoints (ORG-04, ORG-06, PLT-01)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query

from app.api.deps import scoped_service
from app.core.permissions import P
from app.schemas.common import Page, PageParams
from app.schemas.platform import (
    PlatformOrganizationListParams,
    PlatformOrganizationResponse,
    SuspendOrganizationRequest,
)
from app.services.platform import PlatformOrganizationService, to_response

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
