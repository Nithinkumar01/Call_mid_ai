"""Platform AI settings: the transcription and analysis model profiles chosen in the browser.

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
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import PermissionDeniedError, UnprocessableError
from app.core.permissions import P
from app.core.principal import Principal
from app.integrations.ai_keys import ai_key_names
from app.integrations.llm.base import LLMError, LLMRequest, cost_usd_micros
from app.integrations.llm.registry import build_llm_provider
from app.integrations.stt.base import STTError, STTRequest
from app.integrations.stt.registry import build_provider
from app.models import PlatformSetting
from app.schemas.ai import (
    AnalysisProfile,
    AnalysisSettings,
    AnalysisSettingsResponse,
    AnalysisTestResponse,
    ProfileStatus,
    ProfileTestResponse,
    TranscriptionProfile,
    TranscriptionSettings,
    TranscriptionSettingsResponse,
)
from app.services.audit import AuditService, RequestMeta

TRANSCRIPTION_KEY = "transcription"
ANALYSIS_KEY = "analysis"
# A tiny, fixed request for "Test connection": proves URL, key, model and JSON output work.
_TEST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"reply": {"type": "string", "enum": ["ok"]}},
    "required": ["reply"],
    "additionalProperties": False,
}


async def load_transcription_settings(session: AsyncSession) -> TranscriptionSettings:
    row = await session.scalar(
        select(PlatformSetting.value).where(PlatformSetting.key == TRANSCRIPTION_KEY)
    )
    return TranscriptionSettings.model_validate(row or {})


async def load_analysis_settings(session: AsyncSession) -> AnalysisSettings:
    row = await session.scalar(
        select(PlatformSetting.value).where(PlatformSetting.key == ANALYSIS_KEY)
    )
    return AnalysisSettings.model_validate(row or {})


def _check_environment(profile: TranscriptionProfile | AnalysisProfile, settings: Settings) -> None:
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

    def _status(
        self, profiles: Sequence[TranscriptionProfile | AnalysisProfile]
    ) -> tuple[list[ProfileStatus], list[str]]:
        keys = set(ai_key_names())
        status = [
            ProfileStatus(
                name=p.name, key_configured=p.api_key_env is None or p.api_key_env in keys
            )
            for p in profiles
        ]
        return status, sorted(keys)

    @property
    def _test_allowed(self) -> bool:
        return self.settings.environment in ("development", "test")

    def _response(self, value: TranscriptionSettings) -> TranscriptionSettingsResponse:
        status, keys = self._status(value.profiles)
        return TranscriptionSettingsResponse(
            settings=value,
            status=status,
            available_key_names=keys,
            environment=self.settings.environment,
            test_provider_allowed=self._test_allowed,
        )

    def _analysis_response(self, value: AnalysisSettings) -> AnalysisSettingsResponse:
        status, keys = self._status(value.profiles)
        return AnalysisSettingsResponse(
            settings=value,
            status=status,
            available_key_names=keys,
            environment=self.settings.environment,
            test_provider_allowed=self._test_allowed,
        )

    async def _save(
        self, key: str, value: TranscriptionSettings | AnalysisSettings, before_active: str | None
    ) -> None:
        for profile in value.profiles:
            _check_environment(profile, self.settings)
        row = await self.session.get(PlatformSetting, key, with_for_update=True)
        if row is None:
            row = PlatformSetting(key=key)
            self.session.add(row)
        row.value = value.model_dump(mode="json")
        row.updated_by_id = self.principal.user_id
        row.updated_at = datetime.now(UTC)
        self.audit.record(
            "platform.ai_settings_updated",
            organization_id=None,
            actor_user_id=self.principal.user_id,
            resource_type="platform_setting",
            resource_id=key,
            details={
                "active_before": before_active,
                "active_after": value.active_profile,
                "profiles": [p.name for p in value.profiles],
            },
        )
        await self.session.commit()

    # --- transcription -------------------------------------------------------------------
    async def get(self) -> TranscriptionSettingsResponse:
        return self._response(await load_transcription_settings(self.session))

    async def update(self, value: TranscriptionSettings) -> TranscriptionSettingsResponse:
        before = await load_transcription_settings(self.session)
        await self._save(TRANSCRIPTION_KEY, value, before.active_profile)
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

    # --- analysis (LLM) --------------------------------------------------------------------
    async def get_analysis(self) -> AnalysisSettingsResponse:
        return self._analysis_response(await load_analysis_settings(self.session))

    async def update_analysis(self, value: AnalysisSettings) -> AnalysisSettingsResponse:
        before = await load_analysis_settings(self.session)
        await self._save(ANALYSIS_KEY, value, before.active_profile)
        return self._analysis_response(value)

    async def test_analysis(self, profile: AnalysisProfile) -> AnalysisTestResponse:
        _check_environment(profile, self.settings)
        started = time.monotonic()

        def elapsed() -> int:
            return int((time.monotonic() - started) * 1000)

        request = LLMRequest(
            system="You are a connection test. Follow the response format exactly.",
            user='Reply with {"reply": "ok"}.',
            schema=_TEST_SCHEMA,
            schema_name="connection_test",
        )
        try:
            provider = build_llm_provider(profile, environment=self.settings.environment)
            result = await provider.generate(request)
        except LLMError as exc:
            return AnalysisTestResponse(ok=False, latency_ms=elapsed(), message=str(exc))
        micros = cost_usd_micros(profile, result.usage)
        matched = result.content.get("reply") == "ok"
        return AnalysisTestResponse(
            ok=matched,
            latency_ms=elapsed(),
            message=(
                "Connected. The model returned valid JSON in the requested format."
                if matched
                else "Connected, but the model's JSON didn't follow the requested format. "
                "Try another structured-output mode or model."
            ),
            model=result.model,
            input_tokens=result.usage.input_tokens,
            output_tokens=result.usage.output_tokens,
            estimated_cost_usd=Decimal(micros) / 1_000_000 if micros is not None else None,
        )
