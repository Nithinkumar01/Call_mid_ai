"""AI insights: the analysis of one call's transcript (Module 7, AI-01 to AI-12).

* One current row per call. It records the exact transcript it analysed, and is deleted with
  that transcript: insights quote transcript text, so they never outlive the transcript under
  the organization's retention policy.
* Promoted columns (intent, sentiment, resolution, escalation, follow-up, keywords) are what
  dashboards filter and group on (Phase 9). Everything else is in ``result``: the full analysis,
  already validated against its Pydantic schema and with unverifiable evidence removed.
* Every row is traceable (AI-12): provider, model, settings profile, prompt version, tokens,
  estimated cost, latency, and whether it came from the development mock.
"""

from __future__ import annotations

import uuid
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
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import CustomerSentiment, ResolutionStatus, check_in


class AIInsight(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "ai_insights"
    __tenant_index__ = False  # every index below starts with organization_id
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_ai_insights_org_id"),
        UniqueConstraint("call_id", name="uq_ai_insights_call_id"),
        CheckConstraint(
            "customer_sentiment IS NULL OR " + check_in("customer_sentiment", CustomerSentiment),
            name="customer_sentiment",
        ),
        CheckConstraint(
            "resolution_status IS NULL OR " + check_in("resolution_status", ResolutionStatus),
            name="resolution_status",
        ),
        CheckConstraint(
            "sentiment_score IS NULL OR sentiment_score BETWEEN -1 AND 1", name="sentiment_score"
        ),
        CheckConstraint("cardinality(keywords) <= 50", name="keywords_count"),
        CheckConstraint("input_tokens >= 0 AND output_tokens >= 0", name="tokens"),
        ForeignKeyConstraint(
            ["organization_id", "call_id"],
            ["calls.organization_id", "calls.id"],
            ondelete="CASCADE",
            name="fk_ai_insights_call_same_org",
        ),
        ForeignKeyConstraint(
            ["organization_id", "transcript_id"],
            ["transcripts.organization_id", "transcripts.id"],
            ondelete="CASCADE",
            name="fk_ai_insights_transcript_same_org",
        ),
        Index("ix_ai_insights_org_created", "organization_id", "created_at"),
        Index("ix_ai_insights_org_intent", "organization_id", "intent"),
        Index("ix_ai_insights_org_sentiment", "organization_id", "customer_sentiment"),
        Index("ix_ai_insights_keywords", "keywords", postgresql_using="gin"),
    )

    call_id: Mapped[uuid.UUID]
    transcript_id: Mapped[uuid.UUID]
    # Promoted for filtering and analytics; filled in by the sections of the analysis.
    intent: Mapped[str | None] = mapped_column(String(64), default=None)
    customer_sentiment: Mapped[str | None] = mapped_column(String(16), default=None)
    sentiment_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), default=None)
    resolution_status: Mapped[str | None] = mapped_column(String(24), default=None)
    escalation_detected: Mapped[bool | None] = mapped_column(Boolean, default=None)
    follow_up_required: Mapped[bool | None] = mapped_column(Boolean, default=None)
    keywords: Mapped[list[str]] = mapped_column(
        ARRAY(String(64)), default=list, server_default=text("'{}'")
    )
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    evidence_checked: Mapped[int] = mapped_column(Integer, default=0)
    evidence_dropped: Mapped[int] = mapped_column(Integer, default=0)
    # Traceability (AI-12).
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    profile: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int | None] = mapped_column(BigInteger, default=None)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
