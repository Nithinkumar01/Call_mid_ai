"""The caller's organization: profile and settings (ORG-01, ORG-02)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_db,
    get_principal,
    get_request_meta,
    get_settings_dep,
    get_storage,
    scoped_service,
)
from app.core.config import Settings
from app.core.errors import AppError
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.storage.base import ObjectStorage
from app.schemas.organization import (
    LogoUrlResponse,
    OrganizationResponse,
    OrganizationUpdateRequest,
)
from app.services.audit import RequestMeta
from app.services.organization import OrganizationService
from app.services.organization_logo import OrganizationLogoService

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


class _TooLargeError(AppError):
    status_code, code = 413, "file_too_large"


async def logo_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(get_principal),
    storage: ObjectStorage = Depends(get_storage),
    settings: Settings = Depends(get_settings_dep),
) -> OrganizationLogoService:
    return OrganizationLogoService(session, meta, principal, storage, settings)


@router.get("/logo-url", response_model=LogoUrlResponse)
async def logo_url(
    response: Response, service: OrganizationLogoService = Depends(logo_service)
) -> LogoUrlResponse:
    response.headers["Cache-Control"] = "no-store"
    return await service.url()


@router.put("/logo", response_model=LogoUrlResponse)
async def upload_logo(
    request: Request,
    settings: Settings = Depends(get_settings_dep),
    service: OrganizationLogoService = Depends(logo_service),
) -> LogoUrlResponse:
    """Send the image as the raw request body with its ``Content-Type`` (PNG, JPEG or WebP)."""
    limit = settings.logo_max_bytes
    declared_length = request.headers.get("content-length")
    if declared_length and declared_length.isdigit() and int(declared_length) > limit:
        raise _TooLargeError(f"The logo can be at most {limit // 1024} KB.")
    body = bytearray()
    async for chunk in request.stream():  # stop reading as soon as the limit is passed
        body.extend(chunk)
        if len(body) > limit:
            raise _TooLargeError(f"The logo can be at most {limit // 1024} KB.")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    return await service.upload(content_type, bytes(body))


@router.delete("/logo", status_code=status.HTTP_204_NO_CONTENT)
async def remove_logo(service: OrganizationLogoService = Depends(logo_service)) -> Response:
    await service.remove()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
