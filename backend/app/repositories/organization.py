"""Repositories for organizations, branches, subscriptions and plans."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import TenantContextError, get_tenant
from app.models import Branch, Organization, Plan, Subscription
from app.models.enums import SubscriptionStatus
from app.repositories.base import GlobalRepository, TenantRepository

_LIVE_SUBSCRIPTION = (
    SubscriptionStatus.TRIALING.value,
    SubscriptionStatus.ACTIVE.value,
    SubscriptionStatus.PAST_DUE.value,
)


class CurrentOrganizationRepository:
    """The organization of the current tenant context (its tenant key is its own ``id``)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        ctx = get_tenant(session)
        if ctx is None or ctx.organization_id is None:
            raise TenantContextError("CurrentOrganizationRepository requires an organization")
        self.organization_id = ctx.organization_id

    async def get(self) -> Organization | None:
        stmt = select(Organization).where(
            Organization.id == self.organization_id, Organization.deleted_at.is_(None)
        )
        result: Organization | None = await self.session.scalar(stmt)
        return result


class BranchRepository(TenantRepository[Branch]):
    model = Branch

    async def get_by_code(self, code: str) -> Branch | None:
        result: Branch | None = await self.session.scalar(self.scoped().where(Branch.code == code))
        return result


class SubscriptionRepository(TenantRepository[Subscription]):
    model = Subscription

    async def get_live(self) -> Subscription | None:
        stmt = self.scoped().where(Subscription.status.in_(_LIVE_SUBSCRIPTION))
        result: Subscription | None = await self.session.scalar(stmt)
        return result


class PlanRepository(GlobalRepository[Plan]):
    model = Plan

    async def get_active_by_code(self, code: str) -> Plan | None:
        stmt = self._base_select().where(Plan.code == code, Plan.is_active.is_(True))
        result: Plan | None = await self.session.scalar(stmt)
        return result
