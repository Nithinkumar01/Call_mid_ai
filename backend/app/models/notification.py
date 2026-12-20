"""In-app notifications with an email outbox (Module 12: NOT-01 to NOT-03).

One row per recipient. ``dedupe_key`` makes each event notify a person at most once, even when
a job or sweep runs twice. ``email_status`` is the outbox: ``pending`` rows are emailed by the
delivery sweep, so a failing mail server never blocks the work that raised the event.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, UUIDPrimaryKeyMixin
from app.models.enums import EmailStatus, NotificationType, check_in


class Notification(UUIDPrimaryKeyMixin, CreatedAtMixin, TenantMixin, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "dedupe_key", name="uq_notifications_user_dedupe"),
        CheckConstraint(check_in("type", NotificationType), name="type"),
        CheckConstraint(check_in("email_status", EmailStatus), name="email_status"),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["users.organization_id", "users.id"],
            name="fk_notifications_user_same_org",
            ondelete="CASCADE",
        ),
        Index("ix_notifications_user_created", "user_id", text("created_at DESC")),
        Index(
            "ix_notifications_user_unread",
            "user_id",
            postgresql_where=text("read_at IS NULL"),
        ),
        Index(
            "ix_notifications_email_pending",
            "created_at",
            postgresql_where=text("email_status = 'pending'"),
        ),
    )

    user_id: Mapped[uuid.UUID]
    type: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(String(1000), default="")
    link: Mapped[str | None] = mapped_column(
        String(300), default=None
    )  # an app path, e.g. /calls/…
    dedupe_key: Mapped[str] = mapped_column(String(200))
    read_at: Mapped[datetime | None] = mapped_column(default=None)
    email_status: Mapped[str] = mapped_column(String(16), default=EmailStatus.NONE.value)
    email_attempts: Mapped[int] = mapped_column(Integer, default=0)
