"""Usage records (BIL-03): one append-only row per billable processing event.

Written when a transcription, analysis or QA scoring job succeeds, from the result it stored.
Kept independently of the call: deleting a call or purging its transcript under retention does
not erase what was processed. The runtime role can't UPDATE or DELETE rows (migration 0011).
Test-model output is recorded too, flagged ``is_test_data``, and left out of billing totals.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Index, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, UUIDPrimaryKeyMixin
from app.models.enums import UsageKind, check_in


class UsageRecord(UUIDPrimaryKeyMixin, CreatedAtMixin, TenantMixin, Base):
    __tablename__ = "usage_records"
    __tenant_index__ = False
    __table_args__ = (
        CheckConstraint(check_in("kind", UsageKind), name="kind"),
        CheckConstraint(
            "audio_seconds >= 0 AND input_tokens >= 0 AND output_tokens >= 0", name="quantities"
        ),
        # One record per job and kind: a job hook that runs twice records once.
        Index("uq_usage_records_job_kind", "job_id", "kind", unique=True),
        Index("ix_usage_records_org_created", "organization_id", "created_at"),
    )

    call_id: Mapped[uuid.UUID | None] = mapped_column(default=None)  # no FK: survives deletion
    job_id: Mapped[uuid.UUID]
    kind: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False)
    audio_seconds: Mapped[Decimal] = mapped_column(Numeric(12, 3), default=Decimal(0))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int | None] = mapped_column(BigInteger, default=None)
    occurred_at: Mapped[datetime]
