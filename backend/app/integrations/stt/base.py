"""The speech-to-text provider interface (STT-02).

Every provider turns one audio file (a chunk prepared by ``app.integrations.media.audio``) into
text with optional timestamped segments and speaker labels. Errors say whether retrying can help.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from app.integrations.ai_keys import ai_key_names as ai_key_names  # re-exported for callers
from app.integrations.ai_keys import key_value
from app.schemas.ai import TranscriptionProfile


class STTError(Exception):
    """Base class. Messages are shown to admins: they never contain keys or signed URLs."""


class STTTransientError(STTError):
    """Worth retrying: timeouts, rate limits, provider outages."""


class STTPermanentError(STTError):
    """Retrying the same request won't help (bad audio, unsupported parameter)."""


class STTConfigError(STTPermanentError):
    """The profile can't work as configured (missing or rejected key, wrong model or URL)."""


@dataclass(frozen=True, slots=True)
class STTSegment:
    start: Decimal  # seconds from the start of the chunk
    end: Decimal
    text: str
    speaker: str | None = None  # provider's label ("A", "speaker_0", "agent", ...)
    confidence: Decimal | None = None


@dataclass(frozen=True, slots=True)
class STTResult:
    text: str
    segments: list[STTSegment] = field(default_factory=list)
    language: str | None = None
    duration: Decimal | None = None


@dataclass(frozen=True, slots=True)
class STTRequest:
    path: Path
    content_type: str
    duration: Decimal
    language_hint: str | None = None


class STTProvider(Protocol):
    name: str
    model: str
    is_test: bool

    async def transcribe(self, request: STTRequest) -> STTResult: ...


# --- API keys (shared with the analysis models: app.integrations.ai_keys) -------------------


def resolve_key(profile: TranscriptionProfile) -> str | None:
    if profile.api_key_env is None:
        return None
    value = key_value(profile.api_key_env)
    if value is None:
        raise STTConfigError(
            f"The API key variable {profile.api_key_env} isn't set on the server. "
            "Add it to the server's .env file and restart the worker."
        )
    return value
