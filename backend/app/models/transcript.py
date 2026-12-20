"""Transcripts (Module 6) and platform settings (AI model configuration).

* ``transcripts``: one current transcript per call, with the provider, model and settings
  profile that produced it, so every result is traceable (STT-02). ``is_test_data`` marks output
  of the development-only test provider; the UI labels it and it never counts as real.
* ``transcript_segments``: timestamped utterances (STT-04) with the speaker role and how that role
  was decided (STT-05, STT-06).
* ``platform_settings``: global key/value configuration managed by platform admins, such as the
  transcription model profiles. It holds **no secrets**: API keys stay in the server environment
  and a profile only names the environment variable that holds its key.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import SpeakerRole, SpeakerSource, check_in


class Transcript(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "transcripts"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_transcripts_org_id"),
        UniqueConstraint("call_id", name="uq_transcripts_call_id"),
        CheckConstraint(check_in("speaker_source", SpeakerSource), name="speaker_source"),
        ForeignKeyConstraint(
            ["organization_id", "call_id"],
            ["calls.organization_id", "calls.id"],
            ondelete="CASCADE",
            name="fk_transcripts_call_same_org",
        ),
        Index("ix_transcripts_org_created", "organization_id", "created_at"),
    )

    call_id: Mapped[uuid.UUID]
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    profile: Mapped[str] = mapped_column(String(64))
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False)
    language: Mapped[str | None] = mapped_column(String(16), default=None)
    language_hint: Mapped[str | None] = mapped_column(String(16), default=None)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)
    speaker_source: Mapped[str] = mapped_column(String(16))
    full_text: Mapped[str] = mapped_column(Text)
    word_count: Mapped[int] = mapped_column(Integer)
    audio_seconds: Mapped[Decimal] = mapped_column(Numeric(10, 3))  # billed duration (Phase 10)
    chunks: Mapped[int] = mapped_column(SmallInteger, default=1)


class TranscriptSegment(TenantMixin, Base):
    __tablename__ = "transcript_segments"
    __tenant_index__ = False
    __table_args__ = (
        CheckConstraint(check_in("speaker", SpeakerRole), name="speaker"),
        CheckConstraint("end_ms >= start_ms AND start_ms >= 0", name="times"),
        ForeignKeyConstraint(
            ["organization_id", "transcript_id"],
            ["transcripts.organization_id", "transcripts.id"],
            ondelete="CASCADE",
            name="fk_transcript_segments_transcript_same_org",
        ),
    )

    transcript_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    idx: Mapped[int] = mapped_column(Integer, primary_key=True)  # order; Phase 7 cites [S{idx}]
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    speaker: Mapped[str] = mapped_column(String(16))
    raw_speaker: Mapped[str | None] = mapped_column(String(32), default=None)
    channel: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), default=None)


class PlatformSetting(Base):
    """Global configuration (not tenant data). Readable by the runtime, written by platform
    admins only; RLS enforces the write rule in the database as well."""

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default=text("'{}'"))
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=text("now()"))
