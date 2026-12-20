"""Organization profile, settings (ORG-01, ORG-02) and branches (ORG-03)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from app.core.locale import check_language, check_languages, check_timezone
from app.models.enums import Industry

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Timezone = Annotated[str, StringConstraints(max_length=64), AfterValidator(check_timezone)]
Language = Annotated[str, AfterValidator(check_language)]
Languages = Annotated[
    list[str], Field(min_length=1, max_length=20), AfterValidator(check_languages)
]
Country = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
RetentionDays = Annotated[int, Field(ge=1, le=3650)]

DEFAULT_INTENTS = [
    "billing",
    "technical_support",
    "account_change",
    "cancellation",
    "complaint",
    "sales_inquiry",
    "order_status",
    "general_inquiry",
]
_INTENT = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


def _check_intents(values: list[str]) -> list[str]:
    """AI-02: the organization's own intent list. "other" is always added by the system."""
    cleaned: dict[str, None] = {}
    for raw in values:
        value = raw.strip().lower().replace(" ", "_").replace("-", "_")
        if not _INTENT.match(value):
            raise ValueError(f"Invalid intent {raw!r}: use 2-40 letters, digits or underscores")
        if value == "other":
            raise ValueError('"other" is always available; don\'t list it')
        cleaned.setdefault(value, None)
    return list(cleaned)


def _check_phrases(values: list[str]) -> list[str]:
    """AI-05: phrases to find in transcripts, matched exactly (whole words) by code."""
    cleaned: dict[str, None] = {}
    for raw in values:
        value = " ".join(raw.split())
        if not 2 <= len(value) <= 80:
            raise ValueError(f"Tracked phrases must be 2-80 characters: {raw!r}")
        cleaned.setdefault(value, None)
    return list(cleaned)


Intents = Annotated[list[str], Field(min_length=1, max_length=30), AfterValidator(_check_intents)]
TrackedPhrases = Annotated[list[str], Field(max_length=50), AfterValidator(_check_phrases)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NotificationPreferences(_Strict):
    """Which events are also emailed (NOT-02). In-app notifications are always created.
    Plan-limit and trial warnings are always emailed to organization admins."""

    evaluation_ready: bool = True  # a call finished processing (to whoever uploaded it)
    processing_failed: bool = True  # a call couldn't be processed (to whoever uploaded it)
    low_score: bool = True  # a QA score under the threshold (to supervisors and admins)
    escalation: bool = True  # an escalation was detected (to supervisors and admins)
    weekly_summary: bool = False  # stored; the weekly summary email isn't built yet


class OrganizationSettings(_Strict):
    """Stored in ``organizations.settings`` (JSONB). Missing keys take these defaults."""

    allowed_languages: Languages = Field(default_factory=lambda: ["en", "hi", "te"])
    # Whether agents may upload their own recordings (permission matrix: "configurable").
    agents_can_upload: bool = False
    # Stereo recordings: which channel carries the agent (the other is the customer).
    stereo_agent_channel: Literal["left", "right"] = "left"
    # AI analysis: the intents calls are classified into (plus "other"), and phrases to track.
    intent_taxonomy: Intents = Field(default_factory=lambda: list(DEFAULT_INTENTS))
    tracked_phrases: TrackedPhrases = Field(default_factory=list)
    notifications: NotificationPreferences = Field(default_factory=NotificationPreferences)
    # QA scores below this percentage raise a "low QA score" notification (NOT-03).
    low_score_threshold: int = Field(default=60, ge=0, le=100)


class NotificationPreferencesUpdate(_Strict):
    evaluation_ready: bool | None = None
    processing_failed: bool | None = None
    low_score: bool | None = None
    escalation: bool | None = None
    weekly_summary: bool | None = None


class OrganizationSettingsUpdate(_Strict):
    allowed_languages: Languages | None = None
    agents_can_upload: bool | None = None
    stereo_agent_channel: Literal["left", "right"] | None = None
    intent_taxonomy: Intents | None = None
    tracked_phrases: TrackedPhrases | None = None
    notifications: NotificationPreferencesUpdate | None = None
    low_score_threshold: int | None = Field(default=None, ge=0, le=100)


class OrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    status: str
    industry: str
    country: str
    timezone: str
    default_language: str
    retention_days_audio: int
    retention_days_transcript: int
    # Plan limit for both retention values; None = no limit beyond the 3650-day maximum.
    max_retention_days: int | None
    settings: OrganizationSettings
    has_logo: bool = False
    logo_updated_at: datetime | None = None
    created_at: datetime


class LogoUrlResponse(BaseModel):
    """A short-lived signed URL for the logo (``url`` is null when there is no logo)."""

    url: str | None
    expires_at: datetime | None
    updated_at: datetime | None


class OrganizationUpdateRequest(_Strict):
    name: Name | None = None
    industry: Industry | None = None
    country: Country | None = None
    timezone: Timezone | None = None
    default_language: Language | None = None
    retention_days_audio: RetentionDays | None = None
    retention_days_transcript: RetentionDays | None = None
    settings: OrganizationSettingsUpdate | None = None


# --- Branches --------------------------------------------------------------------------------

BranchCode = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9._-]{1,32}$")
]
OptionalText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ()-]{6,32}$")]
City = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]


class BranchCreateRequest(_Strict):
    name: Name
    code: BranchCode
    address: OptionalText | None = None
    city: City | None = None
    phone: Phone | None = None
    timezone: Timezone | None = None


class BranchUpdateRequest(_Strict):
    name: Name | None = None
    code: BranchCode | None = None
    address: OptionalText | None = None
    city: City | None = None
    phone: Phone | None = None
    timezone: Timezone | None = None


class BranchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    code: str
    address: str | None
    city: str | None
    phone: str | None
    timezone: str | None
    created_at: datetime
    updated_at: datetime
    employee_count: int = 0
    team_count: int = 0


class BranchListParams(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
