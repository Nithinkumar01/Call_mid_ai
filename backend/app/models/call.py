"""Calls, their recordings and the processing jobs that work on them (Module 5).

* ``calls`` holds the business event: who took the call, with whom (pseudonymous reference),
  when, and where it is in the processing lifecycle (REC-04, REC-05).
* ``recordings`` holds the audio artifact. The audio itself lives in private object storage;
  this table keeps the storage key, what the uploader declared and what ffprobe measured
  (REC-01 to REC-03), and the content hash used for duplicate detection (REC-10).
* ``processing_jobs`` records each background job, its attempts and its errors, so a job is
  never lost or run twice for the same work.

Every link between these tables, and to users, teams and branches, is a composite
``(organization_id, …)`` foreign key: the database refuses cross-tenant links.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    CallDirection,
    CallSource,
    CallStatus,
    JobKind,
    JobStatus,
    RecordingStatus,
    check_in,
)

# The wording the uploader confirms (REC-08). Bump the version when the wording changes, so each
# call records exactly which statement was attested.
CONSENT_STATEMENT_VERSION = "2026-12-v1"
CONSENT_STATEMENT = (
    "I confirm this call was recorded lawfully, the participants were informed that it was "
    "recorded, and our organization may process it for quality and training."
)


def _same_org_fk(column: str, target: str, name: str, ondelete: str | None = None) -> Any:
    return ForeignKeyConstraint(
        ["organization_id", column],
        [f"{target}.organization_id", f"{target}.id"],
        name=name,
        ondelete=ondelete,
    )


class Call(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "calls"
    __tenant_index__ = False  # every index below starts with organization_id
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_calls_org_id"),
        CheckConstraint(check_in("status", CallStatus), name="status"),
        CheckConstraint(check_in("direction", CallDirection), name="direction"),
        CheckConstraint(check_in("source", CallSource), name="source"),
        CheckConstraint("cardinality(tags) <= 20", name="tags_count"),
        CheckConstraint("duration_seconds IS NULL OR duration_seconds >= 0", name="duration"),
        _same_org_fk("agent_id", "users", "fk_calls_agent_same_org"),
        _same_org_fk("uploaded_by_id", "users", "fk_calls_uploader_same_org"),
        _same_org_fk("consent_confirmed_by_id", "users", "fk_calls_consent_by_same_org"),
        _same_org_fk("team_id", "teams", "fk_calls_team_same_org"),
        _same_org_fk("branch_id", "branches", "fk_calls_branch_same_org"),
        Index("ix_calls_org_created", "organization_id", text("created_at DESC")),
        Index("ix_calls_org_agent_created", "organization_id", "agent_id", text("created_at DESC")),
        Index("ix_calls_org_team_created", "organization_id", "team_id", text("created_at DESC")),
        Index("ix_calls_org_status", "organization_id", "status"),
        # Dashboards filter on when the call happened (started_at, else when it was uploaded).
        Index("ix_calls_org_when", "organization_id", text("coalesce(started_at, created_at)")),
        Index(
            "uq_calls_org_external_id",
            "organization_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    agent_id: Mapped[uuid.UUID]
    # Snapshots taken at upload, so reports keep the team and branch the call belonged to even
    # if the agent moves later.
    team_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    uploaded_by_id: Mapped[uuid.UUID]
    source: Mapped[str] = mapped_column(String(16), default=CallSource.UPLOAD.value)
    external_id: Mapped[str | None] = mapped_column(String(128), default=None)
    customer_ref: Mapped[str | None] = mapped_column(String(64), default=None)
    direction: Mapped[str] = mapped_column(String(16))
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), default=None)
    language: Mapped[str | None] = mapped_column(String(10), default=None)
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(String(32)), default=list, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(20), default=CallStatus.UPLOADING.value)
    failure_code: Mapped[str | None] = mapped_column(String(64), default=None)
    failure_message: Mapped[str | None] = mapped_column(String(500), default=None)
    failure_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    consent_confirmed: Mapped[bool] = mapped_column(Boolean)
    consent_confirmed_by_id: Mapped[uuid.UUID]
    consent_confirmed_at: Mapped[datetime]
    consent_statement_version: Mapped[str] = mapped_column(String(32))
    deleted_at: Mapped[datetime | None] = mapped_column(default=None)
    deleted_by_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class Recording(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "recordings"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_recordings_org_id"),
        UniqueConstraint("call_id", name="uq_recordings_call_id"),  # one current recording
        UniqueConstraint("storage_key", name="uq_recordings_storage_key"),
        UniqueConstraint("upload_key", name="uq_recordings_upload_key"),
        CheckConstraint(check_in("status", RecordingStatus), name="status"),
        CheckConstraint("declared_size_bytes > 0", name="declared_size"),
        CheckConstraint("sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        _same_org_fk("call_id", "calls", "fk_recordings_call_same_org", ondelete="CASCADE"),
        # Duplicate detection (REC-10): one verified copy of the same audio per organization.
        Index(
            "uq_recordings_org_sha256_verified",
            "organization_id",
            "sha256",
            unique=True,
            postgresql_where=text("status = 'verified'"),
        ),
        Index("ix_recordings_org_status", "organization_id", "status"),
    )

    call_id: Mapped[uuid.UUID]
    # Final location, written only by the worker (server-side copy). Browsers upload to
    # ``upload_key``; signed upload URLs can't be revoked, so validated audio must live at a key
    # no client can write to.
    storage_key: Mapped[str] = mapped_column(String(512))
    upload_key: Mapped[str] = mapped_column(String(512))
    upload_key_cleaned_at: Mapped[datetime | None] = mapped_column(default=None)
    status: Mapped[str] = mapped_column(String(16), default=RecordingStatus.PENDING.value)
    original_filename: Mapped[str] = mapped_column(String(255))
    file_extension: Mapped[str] = mapped_column(String(8))
    content_type: Mapped[str] = mapped_column(String(64))
    declared_size_bytes: Mapped[int] = mapped_column(BigInteger)
    multipart_upload_id: Mapped[str | None] = mapped_column(Text, default=None)
    part_count: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    upload_expires_at: Mapped[datetime]
    uploaded_at: Mapped[datetime | None] = mapped_column(default=None)
    # Measured on the server, never taken from the client.
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, default=None)
    sha256: Mapped[str | None] = mapped_column(String(64), default=None)
    container_format: Mapped[str | None] = mapped_column(String(64), default=None)
    codec: Mapped[str | None] = mapped_column(String(32), default=None)
    channels: Mapped[int | None] = mapped_column(SmallInteger, default=None)
    sample_rate: Mapped[int | None] = mapped_column(Integer, default=None)
    bit_rate: Mapped[int | None] = mapped_column(Integer, default=None)
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), default=None)
    verified_at: Mapped[datetime | None] = mapped_column(default=None)
    purged_at: Mapped[datetime | None] = mapped_column(default=None)
    purge_reason: Mapped[str | None] = mapped_column(String(32), default=None)


class ProcessingJob(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "processing_jobs"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_processing_jobs_idempotency_key"),
        CheckConstraint(check_in("status", JobStatus), name="status"),
        CheckConstraint(check_in("kind", JobKind), name="kind"),
        CheckConstraint("attempts >= 0", name="attempts"),
        _same_org_fk("call_id", "calls", "fk_processing_jobs_call_same_org", ondelete="CASCADE"),
        Index("ix_processing_jobs_org_call", "organization_id", "call_id"),
        Index(
            "ix_processing_jobs_open",
            "status",
            "updated_at",
            postgresql_where=text("status IN ('pending', 'running')"),
        ),
    )

    call_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.PENDING.value)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    error_code: Mapped[str | None] = mapped_column(String(64), default=None)
    error_message: Mapped[str | None] = mapped_column(String(500), default=None)
    enqueued_at: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
