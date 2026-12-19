"""The signed-in user's own profile and sessions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError
from app.core.principal import Principal
from app.core.tenancy import bind_tenant
from app.models import Organization, Plan, User
from app.repositories.auth import SessionRepository
from app.repositories.organization import SubscriptionRepository
from app.schemas.auth import (
    MeResponse,
    OrganizationSummary,
    SessionInfo,
    SubscriptionSummary,
    UpdateMeRequest,
)
from app.services.audit import AuditService, RequestMeta


class ProfileService:
    def __init__(self, session: AsyncSession, principal: Principal, meta: RequestMeta) -> None:
        self.session = session
        self.principal = principal
        self.audit = AuditService(session, meta)

    async def _bind(self) -> None:
        await bind_tenant(self.session, self.principal.tenant)

    async def me(self) -> MeResponse:
        await self._bind()
        user = await self.session.get(User, self.principal.user_id)
        if user is None:
            raise NotFoundError()
        org_summary: OrganizationSummary | None = None
        sub_summary: SubscriptionSummary | None = None
        if user.organization_id is not None:
            org = await self.session.get(Organization, user.organization_id)
            org_summary = OrganizationSummary.model_validate(org) if org else None
            sub = await SubscriptionRepository(self.session).get_live()
            plan = await self.session.get(Plan, sub.plan_id) if sub else None
            if sub and plan:
                sub_summary = SubscriptionSummary(
                    plan_code=plan.code,
                    plan_name=plan.name,
                    status=sub.status,
                    trial_ends_at=sub.trial_ends_at,
                    limits=plan.limits,
                )
        return MeResponse(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            phone=user.phone,
            employee_code=user.employee_code,
            status=user.status,
            is_platform_admin=user.is_platform_admin,
            roles=sorted(self.principal.roles),
            permissions=sorted(self.principal.permissions),
            data_scope=self.principal.scope.value,
            organization=org_summary,
            subscription=sub_summary,
            last_login_at=user.last_login_at,
        )

    async def update(self, req: UpdateMeRequest) -> MeResponse:
        await self._bind()
        user = await self.session.get(User, self.principal.user_id, with_for_update=True)
        if user is None:
            raise NotFoundError()
        changes = req.model_dump(exclude_unset=True)
        if "full_name" in changes and changes["full_name"] is not None:
            user.full_name = changes["full_name"]
        if "phone" in changes:
            user.phone = changes["phone"] or None  # empty string clears the phone number
        self.audit.record(
            "user.profile_updated",
            organization_id=user.organization_id,
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            details={"fields": sorted(changes)},
        )
        await self.session.commit()
        return await self.me()

    async def sessions(self) -> list[SessionInfo]:
        await self._bind()
        rows = await SessionRepository(self.session).list_active_for_user(
            self.principal.user_id, datetime.now(UTC)
        )
        return [
            SessionInfo(
                id=r.id,
                created_at=r.created_at,
                last_used_at=r.last_used_at,
                expires_at=r.expires_at,
                ip_address=r.ip_address,
                user_agent=r.user_agent,
                current=r.id == self.principal.session_id,
            )
            for r in rows
        ]

    async def revoke_session(self, session_id: uuid.UUID) -> None:
        await self._bind()
        row = await SessionRepository(self.session).get_for_update(session_id)
        if row is None or row.user_id != self.principal.user_id:
            raise NotFoundError("Session not found.")
        if row.revoked_at is None:
            row.revoked_at = datetime.now(UTC)
            row.revoked_reason = "revoked_by_user"
            self.audit.record(
                "auth.session_revoked",
                organization_id=row.organization_id,
                actor_user_id=self.principal.user_id,
                resource_type="session",
                resource_id=row.id,
            )
        await self.session.commit()
