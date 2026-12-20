"""Platform super-admin: organization list, suspend and reactivate, plan changes and trial
expiry (ORG-04, ORG-06, PLT-01, BIL-04).

Runs under the platform tenant context (RLS admits every organization). It reads organization
metadata and aggregates only (seat usage, last sign-in), never tenant content.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Select, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    UnprocessableError,
)
from app.core.principal import Principal
from app.models import Organization, Plan, Subscription, User, UserSession
from app.models.enums import OrganizationStatus, SubscriptionStatus, UserStatus
from app.repositories.base import Paginated, escape_like
from app.schemas.common import PageParams
from app.schemas.platform import PlatformOrganizationListParams, PlatformOrganizationResponse
from app.services.audit import AuditService, RequestMeta

_LIVE = (
    SubscriptionStatus.TRIALING.value,
    SubscriptionStatus.ACTIVE.value,
    SubscriptionStatus.PAST_DUE.value,
)
# Organization status to return to when a suspension is lifted, from the live subscription.
_STATUS_FOR_SUBSCRIPTION = {
    SubscriptionStatus.TRIALING.value: OrganizationStatus.TRIAL.value,
    SubscriptionStatus.ACTIVE.value: OrganizationStatus.ACTIVE.value,
    SubscriptionStatus.PAST_DUE.value: OrganizationStatus.PAST_DUE.value,
}


@dataclass(frozen=True, slots=True)
class _Row:
    org: Organization
    subscription: Subscription | None
    plan: Plan | None
    seats_used: int
    last_activity_at: datetime | None


class PlatformOrganizationService:
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        if not principal.is_platform_admin:
            raise PermissionDeniedError()
        self.session = session
        self.principal = principal
        self.audit = AuditService(session, meta)

    def _select(self) -> Select[Organization, Subscription, Plan, Any, datetime | None]:
        seats = (
            select(func.count())
            .where(
                User.organization_id == Organization.id,
                User.deleted_at.is_(None),
                User.status != UserStatus.DISABLED.value,
            )
            .correlate(Organization)
            .scalar_subquery()
        )
        last_activity = (
            select(func.max(User.last_login_at))
            .where(User.organization_id == Organization.id)
            .correlate(Organization)
            .scalar_subquery()
        )
        return (
            select(Organization, Subscription, Plan, seats, last_activity)
            .outerjoin(
                Subscription,
                and_(
                    Subscription.organization_id == Organization.id,
                    Subscription.status.in_(_LIVE),
                ),
            )
            .outerjoin(Plan, Plan.id == Subscription.plan_id)
            .where(Organization.deleted_at.is_(None))
        )

    @staticmethod
    def _row(values: Any) -> _Row:
        org, subscription, plan, seats, last = values
        return _Row(org, subscription, plan, int(seats or 0), last)

    async def list(
        self, page: PageParams, params: PlatformOrganizationListParams
    ) -> Paginated[_Row]:
        stmt = self._select()
        if params.status:
            stmt = stmt.where(Organization.status == params.status)
        if params.q:
            pattern = f"%{escape_like(params.q)}%"
            stmt = stmt.where(
                or_(
                    Organization.name.ilike(pattern, escape="\\"),
                    Organization.slug.ilike(pattern, escape="\\"),
                )
            )
        total = await self.session.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = await self.session.execute(
            stmt.order_by(Organization.created_at.desc(), Organization.id)
            .offset(page.offset)
            .limit(page.page_size)
        )
        return Paginated(
            items=[self._row(r) for r in rows.all()],
            total=int(total or 0),
            page=page.page,
            page_size=page.page_size,
        )

    async def get(self, organization_id: uuid.UUID) -> _Row:
        row = (
            await self.session.execute(self._select().where(Organization.id == organization_id))
        ).first()
        if row is None:
            raise NotFoundError("Organization not found.")
        return self._row(row)

    async def change_subscription(
        self,
        organization_id: uuid.UUID,
        *,
        plan_code: str,
        status: str,
        period_end: datetime | None,
        trial_ends_at: datetime | None,
        reason: str,
    ) -> _Row:
        """BIL-04: move the organization to another plan or status (manual invoicing: payment is
        settled outside the product). The old subscription is closed and a new one started, so
        the history is kept. A plan that the organization already outgrows is refused."""
        org = await self._lock(organization_id)
        plan = await self.session.scalar(select(Plan).where(Plan.code == plan_code, Plan.is_active))
        if plan is None:
            raise UnprocessableError("That plan doesn't exist.", code="invalid_plan")
        current = await self.session.scalar(
            select(Subscription)
            .where(Subscription.organization_id == org.id, Subscription.status.in_(_LIVE))
            .with_for_update()
        )
        now = datetime.now(UTC)
        if status != SubscriptionStatus.CANCELLED.value:
            await self._ensure_fits(org.id, plan)
        previous_status = current.status if current is not None else None
        if current is not None:
            current.status = SubscriptionStatus.CANCELLED.value
            current.cancelled_at = now
            await self.session.flush()  # frees the one-live-subscription slot
        new = None
        if status != SubscriptionStatus.CANCELLED.value:
            trialing = status == SubscriptionStatus.TRIALING.value
            end = trial_ends_at if trialing else period_end
            if end is None:
                end = now + timedelta(days=plan.trial_days if trialing and plan.trial_days else 30)
            if end <= now:
                raise UnprocessableError("The end date must be in the future.", code="invalid_end")
            new = Subscription(
                organization_id=org.id,
                plan_id=plan.id,
                status=status,
                trial_ends_at=end if trialing else None,
                current_period_start=now,
                current_period_end=end,
            )
            self.session.add(new)
        if org.status != OrganizationStatus.SUSPENDED.value:
            org.status = (
                OrganizationStatus.CANCELLED.value
                if new is None
                else _STATUS_FOR_SUBSCRIPTION[status]
            )
        self._audit(
            "subscription.changed",
            org.id,
            {
                "reason": reason,
                "from_plan_id": str(current.plan_id) if current else None,
                "from_status": previous_status,
                "plan": plan.code,
                "status": status,
            },
        )
        await self.session.commit()
        return await self.get(org.id)

    async def _ensure_fits(self, organization_id: uuid.UUID, plan: Plan) -> None:
        from app.services.plan_usage import GB, storage_used_bytes
        from app.services.usage import seats_used

        seats = plan.limits.get("seats")
        storage_gb = plan.limits.get("storage_gb")
        used_seats = await seats_used(self.session, organization_id)
        used_storage = await storage_used_bytes(self.session, organization_id)
        problems = {}
        if isinstance(seats, int) and used_seats > seats:
            problems["seats"] = {"used": used_seats, "limit": seats}
        if isinstance(storage_gb, int) and used_storage > storage_gb * GB:
            problems["storage_bytes"] = {"used": used_storage, "limit": storage_gb * GB}
        if problems:
            raise ConflictError(
                "The organization uses more than this plan allows. Free up seats or storage first.",
                code="plan_too_small",
                details=problems,
            )

    async def _lock(self, organization_id: uuid.UUID) -> Organization:
        org = await self.session.scalar(
            select(Organization)
            .where(Organization.id == organization_id, Organization.deleted_at.is_(None))
            .with_for_update()
        )
        if org is None:
            raise NotFoundError("Organization not found.")
        return org

    async def suspend(self, organization_id: uuid.UUID, reason: str) -> _Row:
        org = await self._lock(organization_id)
        if org.status == OrganizationStatus.SUSPENDED.value:
            raise ConflictError("The organization is already suspended.", code="already_suspended")
        if org.status == OrganizationStatus.CANCELLED.value:
            raise ConflictError("A cancelled organization can't be suspended.", code="cancelled")
        now = datetime.now(UTC)
        previous = org.status
        org.status = OrganizationStatus.SUSPENDED.value
        org.suspended_at = now
        org.suspended_reason = reason
        # Logins and API access are already refused for suspended organizations; also end every
        # open session so nothing stays signed in (TEN-09). Data is kept.
        result = await self.session.execute(
            update(UserSession)
            .where(UserSession.organization_id == org.id, UserSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason="organization_suspended")
        )
        self._audit(
            "organization.suspended",
            org.id,
            {
                "reason": reason,
                "previous_status": previous,
                "sessions_revoked": int(result.rowcount),  # type: ignore[attr-defined]
            },
        )
        await self.session.commit()
        return await self.get(org.id)

    async def reactivate(self, organization_id: uuid.UUID) -> _Row:
        org = await self._lock(organization_id)
        if org.status != OrganizationStatus.SUSPENDED.value:
            raise ConflictError("The organization is not suspended.", code="not_suspended")
        subscription = await self.session.scalar(
            select(Subscription).where(
                Subscription.organization_id == org.id, Subscription.status.in_(_LIVE)
            )
        )
        if subscription is None:
            raise ConflictError(
                "The organization has no live subscription to return to.",
                code="no_live_subscription",
            )
        org.status = _STATUS_FOR_SUBSCRIPTION[subscription.status]
        org.suspended_at = None
        org.suspended_reason = None
        self._audit("organization.reactivated", org.id, {"status": org.status})
        await self.session.commit()
        return await self.get(org.id)

    def _audit(self, action: str, organization_id: uuid.UUID, details: dict[str, Any]) -> None:
        self.audit.record(
            action,
            organization_id=organization_id,
            actor_user_id=self.principal.user_id,
            resource_type="organization",
            resource_id=organization_id,
            details=details,
        )


def to_response(row: _Row) -> PlatformOrganizationResponse:
    seats = row.plan.limits.get("seats") if row.plan else None
    return PlatformOrganizationResponse(
        id=row.org.id,
        name=row.org.name,
        slug=row.org.slug,
        status=row.org.status,
        industry=row.org.industry,
        country=row.org.country,
        created_at=row.org.created_at,
        suspended_at=row.org.suspended_at,
        suspended_reason=row.org.suspended_reason,
        plan_code=row.plan.code if row.plan else None,
        plan_name=row.plan.name if row.plan else None,
        subscription_status=row.subscription.status if row.subscription else None,
        trial_ends_at=row.subscription.trial_ends_at if row.subscription else None,
        seats_used=row.seats_used,
        seat_limit=seats if isinstance(seats, int) else None,
        last_activity_at=row.last_activity_at,
    )


async def expire_trials(session: AsyncSession, now: datetime | None = None) -> int:
    """BIL-04: trials past their end date stop being live (uploads and processing then stop;
    sign-in and existing data stay). Runs with the trial-reminder sweep, platform context."""
    now = now or datetime.now(UTC)
    result = await session.execute(
        update(Subscription)
        .where(
            Subscription.status == SubscriptionStatus.TRIALING.value,
            Subscription.trial_ends_at.is_not(None),
            Subscription.trial_ends_at < now,
        )
        .values(status=SubscriptionStatus.EXPIRED.value)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
