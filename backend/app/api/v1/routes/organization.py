"""The caller's organization: profile and settings (ORG-01, ORG-02)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import scoped_service
from app.core.permissions import P
from app.schemas.organization import OrganizationResponse, OrganizationUpdateRequest
from app.services.organization import OrganizationService

router = APIRouter(prefix="/organization", tags=["organization"])

reader = scoped_service(OrganizationService, P.ORG_READ)
editor = scoped_service(OrganizationService, P.ORG_UPDATE)


@router.get("", response_model=OrganizationResponse)
async def get_organization(service: OrganizationService = Depends(reader)) -> OrganizationResponse:
    return await service.get()


@router.patch("", response_model=OrganizationResponse)
async def update_organization(
    body: OrganizationUpdateRequest, service: OrganizationService = Depends(editor)
) -> OrganizationResponse:
    """Update the profile and settings. Settings merge: send only what changes."""
    return await service.update(body)
