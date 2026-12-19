"""Append-only audit trail.

The runtime database role has INSERT and SELECT only on this table (UPDATE/DELETE are revoked
in the RLS migration), so application code cannot rewrite history.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, OptionalTenantMixin, UUIDPrimaryKeyMixin


class AuditLog(UUIDPrimaryKeyMixin, CreatedAtMixin, OptionalTenantMixin, Base):
    __tablename__ = "audit_logs"
    __tenant_index__ = False  # covered by composite indexes below
    __table_args__ = (
        Index("ix_audit_logs_org_created", "organization_id", text("created_at DESC")),
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
        Index("ix_audit_logs_actor", "actor_user_id"),
    )

    # No FK on the actor: audit rows must outlive the user records they mention.
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    actor_type: Mapped[str] = mapped_column(String(20), default="user")  # user|system|api_key
    action: Mapped[str] = mapped_column(String(100))  # e.g. "auth.login_failed"
    resource_type: Mapped[str | None] = mapped_column(String(50), default=None)
    resource_id: Mapped[str | None] = mapped_column(String(64), default=None)
    ip_address: Mapped[str | None] = mapped_column(String(45), default=None)
    user_agent: Mapped[str | None] = mapped_column(String(500), default=None)
    request_id: Mapped[str | None] = mapped_column(String(128), default=None)
    # "metadata" is reserved on declarative classes, so the attribute is named "details".
    details: Mapped[dict[str, Any]] = mapped_column(
        "metadata", default=dict, server_default=text("'{}'")
    )
