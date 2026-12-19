"""Repository layer: tenant scoping independent of RLS, pagination, soft delete."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, TenantContextError, tenant_session
from app.models import Branch, User
from app.repositories.organization import (
    BranchRepository,
    CurrentOrganizationRepository,
    PlanRepository,
)
from app.repositories.user import UserRepository
from app.schemas.common import PageParams

Sessions = async_sessionmaker[AsyncSession]


async def test_tenant_repository_requires_an_organization_context(app_sessions: Sessions) -> None:
    async with tenant_session(app_sessions, None) as s:
        with pytest.raises(TenantContextError):
            UserRepository(s)
    async with tenant_session(app_sessions, TenantContext.for_platform_admin()) as s:
        with pytest.raises(TenantContextError):
            UserRepository(s)


async def test_repository_filters_even_when_rls_is_bypassed(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    """Layer 2 of defense in depth: the owner role bypasses RLS, the repository still filters."""
    a, b = await make_org("A"), await make_org("B")
    user_b = await make_user(b, "victim@b.test")
    async with tenant_session(owner_sessions, TenantContext.for_tenant(a.id)) as s:
        repo = UserRepository(s)
        assert await repo.get(user_b.id) is None
        assert await repo.get_by_email("victim@b.test") is None
        assert (await repo.list(PageParams())).total == 0


async def test_add_assigns_tenant_and_rejects_foreign_tenant(
    app_sessions: Sessions, make_org: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        repo = BranchRepository(s)
        branch = await repo.add(Branch(code="HYD", name="Hyderabad"))
        assert branch.organization_id == a.id
        with pytest.raises(TenantContextError):
            await repo.add(Branch(organization_id=b.id, code="X", name="X"))
        await s.commit()
        assert (await repo.get_by_code("HYD")) is not None


async def test_list_paginates_and_excludes_soft_deleted(
    app_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a = await make_org("A")
    for i in range(7):
        await make_user(a, f"u{i}@a.test", full_name=f"User {i}")
    await make_user(a, "gone@a.test", full_name="Gone", deleted_at=datetime.now(UTC))

    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        repo = UserRepository(s)
        page1 = await repo.list(PageParams(page=1, page_size=3))
        page3 = await repo.list(PageParams(page=3, page_size=3))
        assert page1.total == 7
        assert page1.pages == 3
        assert len(page1.items) == 3
        assert len(page3.items) == 1
        assert await repo.get_by_email("gone@a.test") is None
        assert await repo.count() == 7


async def test_search_escapes_like_wildcards(
    app_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a = await make_org("A")
    await make_user(a, "priya@a.test", full_name="Priya Sharma", employee_code="AG-100")
    await make_user(a, "ravi@a.test", full_name="Ravi Kumar", employee_code="AG-200")
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        repo = UserRepository(s)
        assert [u.full_name for u in (await repo.search(PageParams(), "priya")).items] == [
            "Priya Sharma"
        ]
        assert (await repo.search(PageParams(), "ag-2")).total == 1
        assert (await repo.search(PageParams(), "%")).total == 0  # literal %, not "match all"


async def test_current_organization_repository(app_sessions: Sessions, make_org: Any) -> None:
    a = await make_org("A")
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        org = await CurrentOrganizationRepository(s).get()
        assert org is not None
        assert org.id == a.id


async def test_global_plan_repository_reads_reference_data(app_sessions: Sessions) -> None:
    async with tenant_session(app_sessions, None) as s:
        plan = await PlanRepository(s).get_active_by_code("starter")
        assert plan is not None
        assert plan.limits["seats"] == 15
        assert plan.price_monthly_minor is None  # price not yet decided


async def test_user_model_default_is_invited(app_sessions: Sessions, make_org: Any) -> None:
    a = await make_org("A")
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        user = await UserRepository(s).add(User(email="new@a.test", full_name="New"))
        assert user.status == "invited"
        assert user.password_hash is None
