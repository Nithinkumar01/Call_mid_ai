"""Builds the provider a profile describes."""

from __future__ import annotations

from app.integrations.stt.base import STTConfigError, STTProvider
from app.integrations.stt.openai_compatible import OpenAICompatibleProvider
from app.integrations.stt.test_provider import TestProvider
from app.schemas.ai import TranscriptionProfile


def build_provider(profile: TranscriptionProfile, *, environment: str) -> STTProvider:
    if profile.provider == "test":
        if environment not in ("development", "test"):
            raise STTConfigError("The test provider is only available in development.")
        return TestProvider(speakers=profile.supports_speakers)
    return OpenAICompatibleProvider(profile)
