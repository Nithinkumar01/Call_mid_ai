"""Calls and recording uploads (Module 5)."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.core.locale import check_language
from app.schemas.team import TeamSummary

MAX_UPLOAD_BYTES = 5 * 1024**3  # single S3 PUT / copy limit; plans set lower limits
CallStatusName = Literal[
    "uploading",
    "uploaded",
    "queued",
    "transcribing",
    "transcribed",
    "analyzing",
    "analyzed",
    "evaluating",
    "completed",
    "failed",
]
Direction = Literal["inbound", "outbound"]

_CUSTOMER_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,63}$")
_PHONE_LIKE = re.compile(r"^\+?[0-9][0-9 ()-]{8,}$")
_TAG = re.compile(r"^[\w][\w &-]{0,31}$", re.UNICODE)


def _check_customer_ref(value: str) -> str:
    """REC-04: a *pseudonymous* reference, such as a CRM or ticket id. Raw contact details are
    refused so they don't end up in call metadata, lists and exports."""
    if "@" in value or _PHONE_LIKE.match(value):
        raise ValueError(
            "Use your CRM's customer or ticket ID, not a phone number or email address"
        )
    if not _CUSTOMER_REF.match(value):
        raise ValueError("Use 1-64 letters, digits and . _ : / - (starting with a letter or digit)")
    return value


def _check_tags(values: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in values:
        tag = " ".join(raw.split()).lower()
        if not _TAG.match(tag):
            raise ValueError(f"Invalid tag {raw!r}: use up to 32 letters, digits, spaces, & or -")
        seen.setdefault(tag, None)
    return list(seen)


def _check_started_at(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("Include a timezone offset")
    now = datetime.now(UTC)
    if value > now + timedelta(minutes=5):
        raise ValueError("The call can't start in the future")
    if value < datetime(2000, 1, 1, tzinfo=UTC):
        raise ValueError("The call start time is too far in the past")
    return value


CustomerRef = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=64),
    AfterValidator(_check_customer_ref),
]
ExternalId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
FileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=255)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Upload ---------------------------------------------------------------------------------


class UploadCreateRequest(_Strict):
    agent_id: uuid.UUID
    file_name: FileName
    content_type: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ""
    size_bytes: int = Field(gt=0, le=MAX_UPLOAD_BYTES)
    direction: Direction
    started_at: Annotated[datetime | None, AfterValidator(_check_started_at)] = None
    customer_ref: CustomerRef | None = None
    external_id: ExternalId | None = None
    language: Annotated[str, AfterValidator(check_language)] | None = None
    tags: Annotated[list[str], Field(max_length=20), AfterValidator(_check_tags)] = Field(
        default_factory=list
    )
    # REC-08: the uploader attests the recording is lawful. Anything but ``true`` is refused.
    consent_confirmed: Literal[True]
    consent_statement_version: str = Field(max_length=32)

    @field_validator("file_name")
    @classmethod
    def _basename(cls, value: str) -> str:
        name = value.replace("\\", "/").rsplit("/", 1)[-1]
        name = "".join(ch for ch in name if ch.isprintable())
        if len(name) < 3:
            raise ValueError("Invalid file name")
        return name


class UploadPart(BaseModel):
    part_number: int
    url: str
    size_bytes: int


class UploadTicket(BaseModel):
    """How the browser sends the file: one PUT, or one PUT per part (multipart)."""

    call_id: uuid.UUID
    recording_id: uuid.UUID
    method: Literal["single", "multipart"]
    # The request must carry exactly this Content-Type: it is part of the signature.
    content_type: str
    url: str | None = None
    parts: list[UploadPart] = Field(default_factory=list)
    part_size_bytes: int | None = None
    expires_at: datetime


class UploadOptionsResponse(BaseModel):
    """What the upload form needs: accepted formats, plan allowances and the consent wording."""

    extensions: list[str]
    max_file_bytes: int | None
    storage_remaining_bytes: int | None
    minutes_remaining: int | None
    max_duration_minutes: int
    allowed_languages: list[str]
    consent_statement: str
    consent_statement_version: str
    agents_can_upload: bool


# --- Read models --------------------------------------------------------------------------


class PersonRef(BaseModel):
    id: uuid.UUID
    full_name: str


class RecordingInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: str
    original_filename: str
    content_type: str
    size_bytes: int | None
    declared_size_bytes: int
    container_format: str | None
    codec: str | None
    channels: int | None
    sample_rate: int | None
    duration_seconds: Decimal | None
    uploaded_at: datetime | None
    verified_at: datetime | None
    purged_at: datetime | None
    purge_reason: str | None


class ProcessingInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    kind: str
    status: str
    attempts: int
    max_attempts: int
    error_code: str | None
    error_message: str | None
    updated_at: datetime


class InsightBrief(BaseModel):
    """The few insight fields shown in the calls list."""

    summary_short: str | None
    customer_sentiment: str | None
    intent: str | None
    is_test_data: bool


class CallSummary(BaseModel):
    id: uuid.UUID
    status: CallStatusName
    direction: Direction
    started_at: datetime | None
    duration_seconds: Decimal | None
    language: str | None
    tags: list[str]
    customer_ref: str | None
    external_id: str | None
    agent: PersonRef
    team: TeamSummary | None
    failure_code: str | None
    failure_message: str | None
    created_at: datetime
    insight: InsightBrief | None = None


class CallDetail(CallSummary):
    branch_id: uuid.UUID | None
    uploaded_by: PersonRef
    failure_details: dict[str, object] | None
    consent_confirmed_by: PersonRef
    consent_confirmed_at: datetime
    consent_statement_version: str
    recording: RecordingInfo | None
    processing: list[ProcessingInfo]
    can_play: bool
    has_transcript: bool
    has_insights: bool
    can_reanalyze: bool
    can_reprocess: bool
    has_evaluation: bool = False
    can_reevaluate: bool = False


class PlaybackResponse(BaseModel):
    url: str
    expires_at: datetime
    content_type: str


class CallListParams(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    status: CallStatusName | None = None
    direction: Direction | None = None
    agent_id: uuid.UUID | None = None
    team_id: uuid.UUID | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None


class TranscriptSegmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    idx: int
    start_ms: int
    end_ms: int
    speaker: Literal["agent", "customer", "unknown"]
    channel: int | None
    text: str
    confidence: Decimal | None


class TranscriptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    call_id: uuid.UUID
    provider: str
    model: str
    profile: str
    is_test_data: bool
    language: str | None
    language_hint: str | None
    confidence: Decimal | None
    # channel: roles from stereo channels (reliable); provider: speakers separated by the
    # model, roles estimated; none: no speaker separation.
    speaker_source: Literal["channel", "provider", "none"]
    word_count: int
    audio_seconds: Decimal
    created_at: datetime
    segments: list[TranscriptSegmentResponse]


class InsightResponse(BaseModel):
    """The AI analysis of a call (AI-01 to AI-12). An AI-generated assessment, not verified
    facts; only evidence that passed verification is included."""

    id: uuid.UUID
    call_id: uuid.UUID
    transcript_id: uuid.UUID
    is_test_data: bool
    provider: str
    model: str
    profile: str
    prompt_version: str
    created_at: datetime
    # The analysis itself: summary, sentiment, intent, outcome, agent, tracked_phrases, keywords.
    result: dict[str, object]
    evidence_checked: int
    evidence_dropped: int
    # Usage and estimated cost: shown to organization admins only (None for others).
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: Decimal | None
