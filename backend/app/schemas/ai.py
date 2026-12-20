"""AI model configuration, chosen by platform admins in the browser (STT-02; AI-12).

A *profile* describes one model on one OpenAI-compatible API: OpenAI, the Hugging Face router,
or a self-hosted server. Transcription profiles use ``/audio/transcriptions``; analysis profiles
(LLMs, Phase 7) use ``/chat/completions``. The active profile is used for every new job, so
switching models is a settings change, not a code change.

Security rules:
* No secrets here. A profile names the environment variable holding its API key, and the name
  must start with ``AI_KEY_``. Otherwise a profile could point at a server someone controls and
  name, say, ``DB_OWNER_PASSWORD`` as its "key", sending that secret there.
* Outside development, base URLs must be https and the test provider is refused.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Annotated, Literal
from urllib.parse import urlparse

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

ProviderKind = Literal["openai_compatible", "test"]
ResponseFormat = Literal["diarized_json", "verbose_json", "json"]
LanguageParam = Literal["language", "languages", "none"]

_KEY_ENV = re.compile(r"^AI_KEY_[A-Z0-9_]{1,40}$")
_EXTRA_KEY = re.compile(r"^[a-z_\[\]]{1,40}$")
# Form fields the adapter sets itself; extra parameters may not override them.
_RESERVED = {"file", "model", "response_format", "language", "languages[]", "stream"}

ProfileName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
BaseUrl = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
ModelName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)]
Notes = Annotated[str, StringConstraints(max_length=500)]


def check_key_env(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if not _KEY_ENV.match(value):
        raise ValueError("API key variables must be named AI_KEY_<NAME>, e.g. AI_KEY_OPENAI")
    return value


def check_base_url(value: str) -> None:
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Enter the API base URL, e.g. https://api.openai.com/v1")
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("The base URL can't contain a query, fragment or credentials")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TranscriptionProfile(_Strict):
    name: ProfileName
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    provider: ProviderKind = "openai_compatible"
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)] = ""
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=128)] = ""
    api_key_env: str | None = None
    response_format: ResponseFormat = "verbose_json"
    language_param: LanguageParam = "language"
    # What the model returns. Drives speaker handling and what the UI promises.
    supports_timestamps: bool = True
    supports_speakers: bool = False
    max_upload_mb: int = Field(default=25, ge=1, le=1024)
    chunk_minutes: int = Field(default=20, ge=1, le=240)
    timeout_seconds: int = Field(default=300, ge=10, le=3600)
    # Additional form fields, e.g. {"chunking_strategy": "auto"} for OpenAI's diarize model.
    extra_params: dict[str, str] = Field(default_factory=dict, max_length=10)
    notes: Annotated[str, StringConstraints(max_length=500)] = ""

    @field_validator("api_key_env")
    @classmethod
    def _key_name(cls, value: str | None) -> str | None:
        return check_key_env(value)

    @field_validator("extra_params")
    @classmethod
    def _extras(cls, value: dict[str, str]) -> dict[str, str]:
        for key, item in value.items():
            if not _EXTRA_KEY.match(key) or key in _RESERVED:
                raise ValueError(f"Extra parameter {key!r} isn't allowed")
            if len(item) > 200:
                raise ValueError(f"Extra parameter {key!r} is too long")
        return value

    @model_validator(mode="after")
    def _provider_fields(self) -> TranscriptionProfile:
        if self.provider == "test":
            return self
        if not self.model:
            raise ValueError("Enter the model name")
        check_base_url(self.base_url)
        if self.response_format == "diarized_json" and not self.supports_speakers:
            raise ValueError("diarized_json returns speakers: tick 'Separates speakers'")
        return self


class TranscriptionSettings(_Strict):
    active_profile: ProfileName | None = None
    profiles: list[TranscriptionProfile] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _consistent(self) -> TranscriptionSettings:
        _check_profile_set([p.name for p in self.profiles], self.active_profile)
        return self

    def active(self) -> TranscriptionProfile | None:
        return next((p for p in self.profiles if p.name == self.active_profile), None)


def _check_profile_set(names: list[str], active: str | None) -> None:
    if len(names) != len(set(names)):
        raise ValueError("Profile names must be unique")
    if active is not None and active not in names:
        raise ValueError("The active profile must be one of the profiles")


class ProfileStatus(BaseModel):
    name: str
    key_configured: bool  # the named variable exists on the server (its value is never shown)


class TranscriptionSettingsResponse(BaseModel):
    settings: TranscriptionSettings
    status: list[ProfileStatus]
    available_key_names: list[str]  # AI_KEY_* variables present on the server (names only)
    environment: str
    test_provider_allowed: bool


class ProfileTestRequest(_Strict):
    profile: TranscriptionProfile


class ProfileTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    message: str
    language: str | None = None
    segments: int = 0


# --- Analysis models (LLM, Phase 7) --------------------------------------------------------

StructuredOutput = Literal["json_schema", "json_object", "none"]
MaxTokensParam = Literal["max_tokens", "max_completion_tokens"]
_LLM_RESERVED = {
    "model",
    "messages",
    "response_format",
    "stream",
    "max_tokens",
    "max_completion_tokens",
    "temperature",
    "tools",
    "tool_choice",
    "n",
}
ExtraValue = str | int | float | bool


class AnalysisProfile(_Strict):
    """One chat model on an OpenAI-compatible ``POST {base_url}/chat/completions`` API."""

    name: ProfileName
    label: Label
    provider: ProviderKind = "openai_compatible"
    base_url: BaseUrl = ""
    model: ModelName = ""
    api_key_env: str | None = None
    # How the model is asked for JSON: a strict JSON schema (best), plain JSON mode, or only by
    # instruction. Output is validated on our side in every case.
    structured_output: StructuredOutput = "json_schema"
    max_tokens_param: MaxTokensParam = "max_tokens"
    max_output_tokens: int = Field(default=4096, ge=256, le=64_000)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    context_window_tokens: int = Field(default=32_000, ge=2_000, le=2_000_000)
    timeout_seconds: int = Field(default=120, ge=10, le=1800)
    extra_params: dict[str, ExtraValue] = Field(default_factory=dict, max_length=10)
    # Prices in US dollars per million tokens, as stated by the provider and entered by the
    # platform admin. Never hardcoded; without them, cost is recorded as unknown.
    input_price_per_million: Decimal | None = Field(default=None, ge=0, le=1000)
    output_price_per_million: Decimal | None = Field(default=None, ge=0, le=1000)
    notes: Notes = ""

    @field_validator("api_key_env")
    @classmethod
    def _key_name(cls, value: str | None) -> str | None:
        return check_key_env(value)

    @field_validator("extra_params")
    @classmethod
    def _extras(cls, value: dict[str, ExtraValue]) -> dict[str, ExtraValue]:
        for key, item in value.items():
            if not _EXTRA_KEY.match(key) or key in _LLM_RESERVED:
                raise ValueError(f"Extra parameter {key!r} isn't allowed")
            if isinstance(item, str) and len(item) > 200:
                raise ValueError(f"Extra parameter {key!r} is too long")
        return value

    @model_validator(mode="after")
    def _provider_fields(self) -> AnalysisProfile:
        if self.provider == "test":
            return self
        if not self.model:
            raise ValueError("Enter the model name")
        check_base_url(self.base_url)
        if self.max_output_tokens >= self.context_window_tokens:
            raise ValueError("The output limit must be smaller than the context window")
        return self


class AnalysisSettings(_Strict):
    active_profile: ProfileName | None = None
    profiles: list[AnalysisProfile] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _consistent(self) -> AnalysisSettings:
        _check_profile_set([p.name for p in self.profiles], self.active_profile)
        return self

    def active(self) -> AnalysisProfile | None:
        return next((p for p in self.profiles if p.name == self.active_profile), None)


class AnalysisSettingsResponse(BaseModel):
    settings: AnalysisSettings
    status: list[ProfileStatus]
    available_key_names: list[str]
    environment: str
    test_provider_allowed: bool


class AnalysisTestRequest(_Strict):
    profile: AnalysisProfile


class AnalysisTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    message: str
    model: str | None = None  # as reported by the provider
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: Decimal | None = None
