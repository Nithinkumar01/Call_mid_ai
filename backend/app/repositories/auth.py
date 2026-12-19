"""Data access for authentication: pre-auth lookups, sessions, tokens, roles and audit.

Pre-authentication lookups go through the SECURITY DEFINER functions from migration 0004 and
return routing identifiers only. Everything else runs under the bound tenant context (RLS).
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AuditLog,
    PasswordResetToken,
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)


@dataclass(frozen=True, slots=True)
class UserRoute:
    user_id: uuid.UUID
    organization_id: uuid.UUID | None
    is_platform_admin: bool


@dataclass(frozen=True, slots=True)
class OwnedRoute:
    id: uuid.UUID
    user_id: uuid.UUID
    organization_id: uuid.UUID | None


class PreAuthLookups:
    """Cross-tenant lookups that are allowed before the tenant is known."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def user_by_email(self, email: str) -> UserRoute | None:
        row = (
            await self.session.execute(
                text("SELECT * FROM auth_find_user_by_email(:email)"), {"email": email}
            )
        ).first()
        return UserRoute(row.user_id, row.organization_id, row.is_platform_admin) if row else None

    async def session_by_token_hash(self, token_hash: str) -> OwnedRoute | None:
        row = (
            await self.session.execute(
                text("SELECT * FROM auth_find_session(:h)"), {"h": token_hash}
            )
        ).first()
        return OwnedRoute(row.session_id, row.user_id, row.organization_id) if row else None

    async def password_token_by_hash(self, token_hash: str) -> OwnedRoute | None:
        row = (
            await self.session.execute(
                text("SELECT * FROM auth_find_password_token(:h)"), {"h": token_hash}
            )
        ).first()
        return OwnedRoute(row.token_id, row.user_id, row.organization_id) if row else None

    async def audit_anonymous(
        self,
        action: str,
        *,
        ip: str | None,
        user_agent: str | None,
        request_id: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await self.session.execute(
            text("SELECT audit_log_anonymous(:a, :ip, :ua, :rid, CAST(:m AS jsonb))"),
            {
                "a": action,
                "ip": ip,
                "ua": user_agent,
                "rid": request_id,
                "m": json.dumps(metadata or {}),
            },
        )


class SessionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_for_update(self, session_id: uuid.UUID) -> UserSession | None:
        stmt = select(UserSession).where(UserSession.id == session_id).with_for_update()
        result: UserSession | None = await self.session.scalar(stmt)
        return result

    async def get(self, session_id: uuid.UUID) -> UserSession | None:
        return await self.session.get(UserSession, session_id)

    async def list_active_for_user(self, user_id: uuid.UUID, now: datetime) -> list[UserSession]:
        stmt = (
            select(UserSession)
            .where(
                UserSession.user_id == user_id,
                UserSession.revoked_at.is_(None),
                UserSession.expires_at > now,
            )
            .order_by(UserSession.created_at.desc())
        )
        return list(await self.session.scalars(stmt))

    async def revoke_family(self, family_id: uuid.UUID, now: datetime, reason: str) -> int:
        result = await self.session.execute(
            update(UserSession)
            .where(UserSession.family_id == family_id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=reason)
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def revoke_all_for_user(
        self, user_id: uuid.UUID, now: datetime, reason: str, *, except_id: uuid.UUID | None = None
    ) -> int:
        stmt = update(UserSession).where(
            UserSession.user_id == user_id, UserSession.revoked_at.is_(None)
        )
        if except_id is not None:
            stmt = stmt.where(UserSession.id != except_id)
        result = await self.session.execute(stmt.values(revoked_at=now, revoked_reason=reason))
        return int(result.rowcount)  # type: ignore[attr-defined]


class PasswordTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_for_update(self, token_id: uuid.UUID) -> PasswordResetToken | None:
        stmt = select(PasswordResetToken).where(PasswordResetToken.id == token_id).with_for_update()
        result: PasswordResetToken | None = await self.session.scalar(stmt)
        return result

    async def invalidate_unused(self, user_id: uuid.UUID, now: datetime) -> None:
        await self.session.execute(
            update(PasswordResetToken)
            .where(PasswordResetToken.user_id == user_id, PasswordResetToken.used_at.is_(None))
            .values(used_at=now)
        )


class RoleRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def system_roles_by_code(self) -> dict[str, Role]:
        roles = await self.session.scalars(
            select(Role).where(Role.organization_id.is_(None), Role.is_system.is_(True))
        )
        return {r.code: r for r in roles}

    async def roles_and_permissions(
        self, user_id: uuid.UUID
    ) -> tuple[frozenset[str], frozenset[str]]:
        rows = (
            await self.session.execute(
                select(Role.code, Permission.code)
                .select_from(UserRole)
                .join(Role, Role.id == UserRole.role_id)
                .outerjoin(RolePermission, RolePermission.role_id == Role.id)
                .outerjoin(Permission, Permission.id == RolePermission.permission_id)
                .where(UserRole.user_id == user_id)
            )
        ).all()
        roles = frozenset(r[0] for r in rows)
        perms = frozenset(r[1] for r in rows if r[1] is not None)
        return roles, perms

    async def role_codes_for_users(self, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
        if not user_ids:
            return {}
        rows = (
            await self.session.execute(
                select(UserRole.user_id, Role.code)
                .join(Role, Role.id == UserRole.role_id)
                .where(UserRole.user_id.in_(user_ids))
                .order_by(Role.code)
            )
        ).all()
        result: dict[uuid.UUID, list[str]] = {uid: [] for uid in user_ids}
        for uid, code in rows:
            result[uid].append(code)
        return result

    async def set_user_roles(
        self,
        user: User,
        role_codes: set[str],
        granted_by: uuid.UUID | None,
    ) -> None:
        by_code = await self.system_roles_by_code()
        await self.session.execute(
            UserRole.__table__.delete().where(UserRole.user_id == user.id)  # type: ignore[attr-defined]
        )
        for code in sorted(role_codes):
            self.session.add(
                UserRole(
                    user_id=user.id,
                    role_id=by_code[code].id,
                    organization_id=user.organization_id,
                    granted_by=granted_by,
                )
            )
        await self.session.flush()

    async def count_active_with_role(self, organization_id: uuid.UUID, role_code: str) -> int:
        stmt = (
            select(func.count())
            .select_from(UserRole)
            .join(Role, Role.id == UserRole.role_id)
            .join(User, User.id == UserRole.user_id)
            .where(
                User.organization_id == organization_id,
                Role.code == role_code,
                User.status == "active",
                User.deleted_at.is_(None),
            )
        )
        return int(await self.session.scalar(stmt) or 0)


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def add(self, entry: AuditLog) -> None:
        self.session.add(entry)
