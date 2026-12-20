"""Automated quality assurance (Module 8: QA-01 to QA-09).

* ``qa_templates``: an organization's scorecards. One active template may be the default; it is
  used to evaluate every analysed call.
* ``qa_template_versions``: **immutable** snapshots of a template's criteria and scoring rules.
  Saving a template always creates a new version; an evaluation records the exact version it
  used, so editing a template never changes past scores (QA-04).
* ``evaluations``: one per call and template, with the AI's totals and the final totals.
* ``evaluation_scores``: per criterion, the AI's original result, points, explanation and
  verified evidence, and the final result after any review (QA-05, QA-08).
* ``evaluation_corrections``: the append-only history of overrides, finalization and
  reopening (QA-09). Append-only: the runtime role has no UPDATE, DELETE or TRUNCATE on it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import (
    Base,
    CreatedAtMixin,
    TenantMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)
from app.models.enums import (
    CorrectionAction,
    CriterionResult,
    EvaluationStatus,
    TemplateStatus,
    check_in,
)


def _fk(column: str, target: str, name: str, ondelete: str | None = None) -> Any:
    return ForeignKeyConstraint(
        ["organization_id", column],
        [f"{target}.organization_id", f"{target}.id"],
        name=name,
        ondelete=ondelete,
    )


class QATemplate(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "qa_templates"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_qa_templates_org_id"),
        CheckConstraint(check_in("status", TemplateStatus), name="status"),
        CheckConstraint("current_version >= 1", name="current_version"),
        CheckConstraint("NOT is_default OR status = 'active'", name="default_is_active"),
        Index(
            "uq_qa_templates_org_name_active",
            "organization_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "uq_qa_templates_one_default",
            "organization_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(16), default=TemplateStatus.ACTIVE.value)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class QATemplateVersion(UUIDPrimaryKeyMixin, CreatedAtMixin, TenantMixin, Base):
    """Never updated after creation (the service never does; scores reference it)."""

    __tablename__ = "qa_template_versions"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_qa_template_versions_org_id"),
        UniqueConstraint("template_id", "version", name="uq_qa_template_versions_version"),
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint("max_score > 0", name="max_score"),
        CheckConstraint("critical_fail_mode IN ('zero', 'cap')", name="critical_fail_mode"),
        CheckConstraint(
            "(critical_fail_mode = 'cap') = (cap_percent IS NOT NULL)", name="cap_percent_set"
        ),
        CheckConstraint("cap_percent IS NULL OR cap_percent BETWEEN 0 AND 100", name="cap_range"),
        _fk("template_id", "qa_templates", "fk_qa_template_versions_template_same_org", "CASCADE"),
    )

    template_id: Mapped[uuid.UUID]
    version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(120))
    criteria: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    max_score: Mapped[int] = mapped_column(Integer)
    critical_fail_mode: Mapped[str] = mapped_column(String(8), default="zero")
    cap_percent: Mapped[int | None] = mapped_column(Integer, default=None)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(default=None)


class Evaluation(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "evaluations"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_evaluations_org_id"),
        UniqueConstraint("call_id", "template_id", name="uq_evaluations_call_template"),
        CheckConstraint(check_in("status", EvaluationStatus), name="status"),
        CheckConstraint(
            "ai_percent IS NULL OR ai_percent BETWEEN 0 AND 100", name="ai_percent_range"
        ),
        CheckConstraint(
            "final_percent IS NULL OR final_percent BETWEEN 0 AND 100", name="final_percent_range"
        ),
        CheckConstraint(
            "(status = 'finalized') = (finalized_at IS NOT NULL)", name="finalized_consistent"
        ),
        _fk("call_id", "calls", "fk_evaluations_call_same_org", "CASCADE"),
        _fk("template_id", "qa_templates", "fk_evaluations_template_same_org"),
        _fk("template_version_id", "qa_template_versions", "fk_evaluations_version_same_org"),
        _fk("transcript_id", "transcripts", "fk_evaluations_transcript_same_org", "CASCADE"),
        Index("ix_evaluations_org_status", "organization_id", "status"),
        Index("ix_evaluations_org_created", "organization_id", "created_at"),
    )

    call_id: Mapped[uuid.UUID]
    template_id: Mapped[uuid.UUID]
    template_version_id: Mapped[uuid.UUID]
    transcript_id: Mapped[uuid.UUID]
    status: Mapped[str] = mapped_column(String(16), default=EvaluationStatus.AI_COMPLETED.value)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)
    # Totals are computed by code from the per-criterion results, never taken from the model.
    ai_points: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), default=None)
    ai_max_points: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), default=None)
    ai_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), default=None)
    ai_critical_failed: Mapped[bool] = mapped_column(Boolean, default=False)
    final_points: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), default=None)
    final_max_points: Mapped[Decimal | None] = mapped_column(Numeric(8, 2), default=None)
    final_percent: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), default=None)
    final_critical_failed: Mapped[bool] = mapped_column(Boolean, default=False)
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    finalized_at: Mapped[datetime | None] = mapped_column(default=None)
    # Traceability (as for insights).
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    profile: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    is_test_data: Mapped[bool] = mapped_column(Boolean, default=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd_micros: Mapped[int | None] = mapped_column(BigInteger, default=None)
    evidence_dropped: Mapped[int] = mapped_column(Integer, default=0)


class EvaluationScore(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "evaluation_scores"
    __tenant_index__ = False
    __table_args__ = (
        UniqueConstraint("evaluation_id", "criterion_key", name="uq_evaluation_scores_criterion"),
        CheckConstraint(check_in("ai_result", CriterionResult), name="ai_result"),
        CheckConstraint(check_in("final_result", CriterionResult), name="final_result"),
        CheckConstraint("ai_points IS NULL OR ai_points >= 0", name="ai_points"),
        CheckConstraint("final_points IS NULL OR final_points >= 0", name="final_points"),
        _fk("evaluation_id", "evaluations", "fk_evaluation_scores_evaluation_same_org", "CASCADE"),
    )

    evaluation_id: Mapped[uuid.UUID]
    criterion_key: Mapped[str] = mapped_column(String(40))
    ai_result: Mapped[str] = mapped_column(String(24))
    ai_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), default=None)
    ai_explanation: Mapped[str] = mapped_column(Text, default="")
    ai_evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    final_result: Mapped[str] = mapped_column(String(24))
    final_points: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), default=None)
    overridden: Mapped[bool] = mapped_column(Boolean, default=False)


class EvaluationCorrection(UUIDPrimaryKeyMixin, CreatedAtMixin, TenantMixin, Base):
    """Append-only (the runtime role may not UPDATE or DELETE it): who changed what, when, why."""

    __tablename__ = "evaluation_corrections"
    __tenant_index__ = False
    __table_args__ = (
        CheckConstraint(check_in("action", CorrectionAction), name="action"),
        CheckConstraint(
            "action <> 'override' OR (criterion_key IS NOT NULL AND length(reason) >= 3)",
            name="override_has_reason",
        ),
        _fk(
            "evaluation_id",
            "evaluations",
            "fk_evaluation_corrections_evaluation_same_org",
            "CASCADE",
        ),
        Index("ix_evaluation_corrections_evaluation", "evaluation_id", "created_at"),
    )

    evaluation_id: Mapped[uuid.UUID]
    action: Mapped[str] = mapped_column(String(16))
    criterion_key: Mapped[str | None] = mapped_column(String(40), default=None)
    before: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    after: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reason: Mapped[str] = mapped_column(String(1000), default="")
    actor_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
