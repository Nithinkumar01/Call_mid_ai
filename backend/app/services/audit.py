"""Audit trail service (SEC-06).

Entries are written in the same transaction as the change they describe, so an action and its
audit record commit (or roll back) together. Never put secrets, passwords or tokens in details.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


@dataclass(frozen=True, slots=True)
class RequestMeta:
    ip: str | None
    user_agent: str | None
    request_id: str | None


class AuditService:
    def __init__(self, session: AsyncSession, meta: RequestMeta) -> None:
        self.session = session
        self.meta = meta

    def record(
        self,
        action: str,
        *,
        organization_id: uuid.UUID | None,
        actor_user_id: uuid.UUID | None,
        resource_type: str | None = None,
        resource_id: uuid.UUID | str | None = None,
        details: dict[str, Any] | None = None,
        actor_type: str = "user",
    ) -> None:
        self.session.add(
            AuditLog(
                organization_id=organization_id,
                actor_user_id=actor_user_id,
                actor_type=actor_type,
                action=action,
                resource_type=resource_type,
                resource_id=str(resource_id) if resource_id is not None else None,
                ip_address=self.meta.ip,
                user_agent=self.meta.user_agent,
                request_id=self.meta.request_id,
                details=details or {},
            )
        )
