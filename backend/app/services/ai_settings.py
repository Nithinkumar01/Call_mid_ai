"""Platform AI settings: the transcription model profiles chosen in the browser.

Only platform admins (``platform:config.manage``) can read or change them; the database's RLS
policy also refuses writes outside the platform context. Changes are audited.
"""

from __future__ import annotations

import io
import math
import struct
import tempfile
import time
import wave
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import PermissionDeniedError, UnprocessableError
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.stt.base import STTError, STTRequest, ai_key_names
from app.integrations.stt.registry import build_provider
from app.models import PlatformSetting
from app.schemas.ai import (
    ProfileStatus,
    ProfileTestResponse,
    TranscriptionProfile,
    TranscriptionSettings,
    TranscriptionSettingsResponse,
)
from app.services.audit import AuditService, RequestMeta

TRANSCRIPTION_KEY = "transcription"


async def load_transcription_settings(session: AsyncSession) -> TranscriptionSettings:
    row = await session.scalar(
        select(PlatformSetting.value).where(PlatformSetting.key == TRANSCRIPTION_KEY)
    )
    return TranscriptionSettings.model_validate(row or {})


def _check_environment(profile: TranscriptionProfile, settings: Settings) -> None:
    if settings.environment in ("development", "test"):
        return
    if profile.provider == "test":
        raise UnprocessableError(
            "The test provider is only available in development.", code="test_provider_disabled"
        )
    if not profile.base_url.startswith("https://"):
        raise UnprocessableError(
            "Use an https:// base URL outside development.", code="insecure_base_url"
        )


def _test_clip() -> tuple[bytes, Decimal]:
    """Two seconds of tone: enough to check the URL, key and model without real speech."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(
            b"".join(
                struct.pack("<h", int(4000 * math.sin(2 * math.pi * 440 * n / 16000)))
                for n in range(32000)
            )
        )
    return buf.getvalue(), Decimal(2)


class PlatformAISettingsService:
    def __init__(
        self, session: AsyncSession, meta: RequestMeta, principal: Principal, settings: Settings
    ) -> None:
        if not principal.is_platform_admin or not principal.has(P.PLATFORM_CONFIG_MANAGE):
            raise PermissionDeniedError()
        self.session = session
        self.principal = principal
        self.settings = settings
        self.audit = AuditService(session, meta)

    def _response(self, value: TranscriptionSettings) -> TranscriptionSettingsResponse:
        keys = set(ai_key_names())
        return TranscriptionSettingsResponse(
            settings=value,
            status=[
                ProfileStatus(
                    name=p.name,
                    key_configured=p.api_key_env is None or p.api_key_env in keys,
                )
                for p in value.profiles
            ],
            available_key_names=sorted(keys),
            environment=self.settings.environment,
            test_provider_allowed=self.settings.environment in ("development", "test"),
        )

    async def get(self) -> TranscriptionSettingsResponse:
        return self._response(await load_transcription_settings(self.session))

    async def update(self, value: TranscriptionSettings) -> TranscriptionSettingsResponse:
        for profile in value.profiles:
            _check_environment(profile, self.settings)
        row = await self.session.get(PlatformSetting, TRANSCRIPTION_KEY, with_for_update=True)
        before = TranscriptionSettings.model_validate(row.value if row else {})
        if row is None:
            row = PlatformSetting(key=TRANSCRIPTION_KEY)
            self.session.add(row)
        row.value = value.model_dump(mode="json")
        row.updated_by_id = self.principal.user_id
        row.updated_at = datetime.now(UTC)
        self.audit.record(
            "platform.ai_settings_updated",
            organization_id=None,
            actor_user_id=self.principal.user_id,
            resource_type="platform_setting",
            resource_id=TRANSCRIPTION_KEY,
            details={
                "active_before": before.active_profile,
                "active_after": value.active_profile,
                "profiles": [p.name for p in value.profiles],
            },
        )
        await self.session.commit()
        return self._response(value)

    async def test(self, profile: TranscriptionProfile) -> ProfileTestResponse:
        _check_environment(profile, self.settings)
        audio, duration = _test_clip()
        started = time.monotonic()
        try:
            provider = build_provider(profile, environment=self.settings.environment)
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "test.wav"
                path.write_bytes(audio)
                result = await provider.transcribe(STTRequest(path, "audio/wav", duration))
        except STTError as exc:
            return ProfileTestResponse(
                ok=False, latency_ms=int((time.monotonic() - started) * 1000), message=str(exc)
            )
        return ProfileTestResponse(
            ok=True,
            latency_ms=int((time.monotonic() - started) * 1000),
            message=(
                "Connected. The model answered a 2-second test tone "
                "(an empty or odd transcript is normal for a tone)."
            ),
            language=result.language,
            segments=len(result.segments),
        )
