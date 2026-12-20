"""Platform AI settings: choose the transcription model in the browser (platform admins)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db, get_request_meta, get_settings_dep, require
from app.core.config import Settings
from app.core.permissions import P
from app.core.principal import Principal
from app.schemas.ai import (
    ProfileTestRequest,
    ProfileTestResponse,
    TranscriptionSettings,
    TranscriptionSettingsResponse,
)
from app.services.ai_settings import PlatformAISettingsService
from app.services.audit import RequestMeta

router = APIRouter(prefix="/platform/ai", tags=["platform"])


async def ai_settings_service(
    session: AsyncSession = Depends(get_db),
    meta: RequestMeta = Depends(get_request_meta),
    principal: Principal = Depends(require(P.PLATFORM_CONFIG_MANAGE)),
    settings: Settings = Depends(get_settings_dep),
) -> PlatformAISettingsService:
    return PlatformAISettingsService(session, meta, principal, settings)


@router.get("/transcription", response_model=TranscriptionSettingsResponse)
async def get_transcription_settings(
    service: PlatformAISettingsService = Depends(ai_settings_service),
) -> TranscriptionSettingsResponse:
    return await service.get()


@router.put("/transcription", response_model=TranscriptionSettingsResponse)
async def update_transcription_settings(
    body: TranscriptionSettings,
    service: PlatformAISettingsService = Depends(ai_settings_service),
) -> TranscriptionSettingsResponse:
    """Replace the profiles and the active profile. New transcriptions use the active one."""
    return await service.update(body)


@router.post("/transcription/test", response_model=ProfileTestResponse)
async def check_transcription_profile(
    body: ProfileTestRequest,
    service: PlatformAISettingsService = Depends(ai_settings_service),
) -> ProfileTestResponse:
    """Send a 2-second test tone with this profile (saved or not) and report what happened."""
    return await service.test(body.profile)
