"""The analysis-model (LLM) provider interface (Phase 7, AI-12).

The analysis code asks a provider for *JSON that matches a schema* and never knows which
provider answered. Providers only parse JSON; validating it against the Pydantic model (and the
one repair attempt) happens in the analysis service.

Errors say whether retrying can help, and their messages never contain keys.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

from app.integrations.ai_keys import key_value
from app.schemas.ai import AnalysisProfile


class LLMError(Exception):
    """Base class. Messages are shown to admins: they never contain keys."""


class LLMTransientError(LLMError):
    """Worth retrying: timeouts, rate limits, provider outages."""


class LLMPermanentError(LLMError):
    """Retrying the same request won't help (refused input, unsupported parameter)."""


class LLMConfigError(LLMPermanentError):
    """The profile can't work as configured (missing or rejected key, wrong model or URL)."""


class LLMOutputError(LLMError):
    """The model answered, but not with usable JSON (invalid, cut off, refused). The caller may
    retry once with a repair prompt. ``usage`` is what the unusable answer still cost."""

    def __init__(self, message: str, raw_text: str = "", usage: LLMUsage | None = None) -> None:
        super().__init__(message)
        self.raw_text = raw_text[:20_000]
        self.usage = usage


@dataclass(frozen=True, slots=True)
class LLMRequest:
    system: str
    user: str
    schema: dict[str, Any]  # JSON Schema of the expected answer
    schema_name: str = "analysis"


@dataclass(frozen=True, slots=True)
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True, slots=True)
class LLMResult:
    content: dict[str, Any]  # parsed JSON; not yet validated against the Pydantic model
    raw_text: str
    usage: LLMUsage
    model: str  # as reported by the provider (may include a dated version)
    latency_ms: int


class LLMProvider(Protocol):
    name: str
    model: str
    is_test: bool

    async def generate(self, request: LLMRequest) -> LLMResult: ...


def resolve_key(profile: AnalysisProfile) -> str | None:
    if profile.api_key_env is None:
        return None
    value = key_value(profile.api_key_env)
    if value is None:
        raise LLMConfigError(
            f"The API key variable {profile.api_key_env} isn't set on the server. "
            "Add it to the server's .env file and restart the worker."
        )
    return value


def cost_usd_micros(profile: AnalysisProfile, usage: LLMUsage) -> int | None:
    """Estimated cost in millionths of a US dollar, from the prices entered in the profile.

    A price per *million* tokens in dollars is exactly the price per token in micro-dollars.
    ``None`` when a price isn't entered: unknown is recorded as unknown, never as zero.
    """
    if profile.input_price_per_million is None or profile.output_price_per_million is None:
        return None
    total = (
        usage.input_tokens * profile.input_price_per_million
        + usage.output_tokens * profile.output_price_per_million
    )
    return int(Decimal(total).to_integral_value(rounding=ROUND_HALF_UP))
