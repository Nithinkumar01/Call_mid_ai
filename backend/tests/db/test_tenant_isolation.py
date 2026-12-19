"""Tenant isolation enforced by PostgreSQL RLS for the runtime role.

Every test connects as the real ``callmind_app`` role. Data is arranged as the owner.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import Settings
from app.core.tenancy import TenantContext, bind_tenant, tenant_session
from app.models import AuditLog, Branch, Organization, Role, User

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def two_tenants(make_org: Any, make_user: Any, make_branch: Any) -> dict[str, Any]:
    a = await make_org("Acme BPO")
    b = await make_org("Beta Hospital", industry="healthcare")
    users_a = [await make_user(a, f"a{i}@acme.test") for i in range(3)]
    users_b = [await make_user(b, f"b{i}@beta.test") for i in range(2)]
    branch_a = await make_branch(a, "HYD")
    branch_b = await make_branch(b, "BLR")
    admin = await make_user(None, "root@callmind.test")
    return {
        "a": a,
        "b": b,
        "users_a": users_a,
        "users_b": users_b,
        "branch_a": branch_a,
        "branch_b": branch_b,
        "platform_admin": admin,
    }


async def _emails(session: AsyncSession) -> set[str]:
    return set(await session.scalars(select(User.email)))


async def test_without_context_no_tenant_rows_are_visible(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    async with tenant_session(app_sessions, None) as s:
        assert await s.scalar(select(func.count()).select_from(User)) == 0
        assert await s.scalar(select(func.count()).select_from(Organization)) == 0
        assert await s.scalar(select(func.count()).select_from(Branch)) == 0
    # A plain session that never had a context bound is equally blind.
    async with app_sessions() as s:
        assert (await s.execute(text("SELECT count(*) FROM users"))).scalar() == 0


async def test_tenant_sees_only_its_own_rows_via_orm(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a = two_tenants["a"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert await _emails(s) == {"a0@acme.test", "a1@acme.test", "a2@acme.test"}
        orgs = list(await s.scalars(select(Organization)))
        assert [o.id for o in orgs] == [a.id]
        assert [br.code for br in await s.scalars(select(Branch))] == ["HYD"]


async def test_raw_sql_is_also_isolated(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    """Even hand-written SQL with no WHERE clause cannot read another tenant."""
    b = two_tenants["b"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(b.id)) as s:
        rows = (await s.execute(text("SELECT email, organization_id FROM users"))).all()
    assert {r.email for r in rows} == {"b0@beta.test", "b1@beta.test"}
    assert {r.organization_id for r in rows} == {b.id}


async def test_direct_lookup_of_other_tenants_row_returns_nothing(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a, user_b = two_tenants["a"], two_tenants["users_b"][0]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert await s.get(User, user_b.id) is None
        assert await s.get(Organization, two_tenants["b"].id) is None


async def test_cannot_insert_rows_for_another_tenant(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a, b = two_tenants["a"], two_tenants["b"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        s.add(Branch(organization_id=b.id, code="EVIL", name="Injected"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            await s.flush()


async def test_cannot_update_or_delete_other_tenants_rows(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a, branch_b = two_tenants["a"], two_tenants["branch_b"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s, s.begin():
        updated = await s.execute(
            text("UPDATE branches SET name = 'hacked' WHERE id = :id"), {"id": branch_b.id}
        )
        deleted = await s.execute(
            text("DELETE FROM users WHERE organization_id = :o"), {"o": two_tenants["b"].id}
        )
        assert updated.rowcount == 0  # type: ignore[attr-defined]
        assert deleted.rowcount == 0  # type: ignore[attr-defined]


async def test_cannot_move_own_row_into_another_tenant(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a, b, branch_a = two_tenants["a"], two_tenants["b"], two_tenants["branch_a"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        with pytest.raises(ProgrammingError, match="row-level security"):
            await s.execute(
                update(Branch).where(Branch.id == branch_a.id).values(organization_id=b.id)
            )


async def test_context_survives_commit_and_applies_to_next_transaction(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a = two_tenants["a"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert len(await _emails(s)) == 3
        await s.commit()  # ends the transaction; SET LOCAL values are gone...
        assert len(await _emails(s)) == 3  # ...but the listener re-applies them on begin


async def test_pooled_connection_does_not_leak_previous_tenant(
    settings: Settings, two_tenants: dict[str, Any]
) -> None:
    """With a single pooled connection, the next session must not inherit tenant A."""
    engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    try:
        factory = async_sessionmaker(engine)
        async with tenant_session(factory, TenantContext.for_tenant(two_tenants["a"].id)) as s:
            assert len(await _emails(s)) == 3
            await s.commit()
        async with factory() as s:  # same physical connection, no context bound
            assert await _emails(s) == set()
            pid = await s.scalar(text("SELECT current_setting('app.current_org_id', true)"))
            assert pid in (None, "")
    finally:
        await engine.dispose()


async def test_rebinding_mid_transaction_switches_tenant(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    async with app_sessions() as s:
        await bind_tenant(s, TenantContext.for_tenant(two_tenants["a"].id))
        assert len(await _emails(s)) == 3
        await bind_tenant(s, TenantContext.for_tenant(two_tenants["b"].id))
        assert len(await _emails(s)) == 2


async def test_platform_admin_context_sees_all_tenants(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    async with tenant_session(app_sessions, TenantContext.for_platform_admin()) as s:
        assert await s.scalar(select(func.count()).select_from(Organization)) == 2
        # 3 + 2 tenant users + the platform admin (organization_id IS NULL)
        assert await s.scalar(select(func.count()).select_from(User)) == 6


async def test_platform_only_rows_are_hidden_from_tenants(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    async with tenant_session(app_sessions, TenantContext.for_tenant(two_tenants["a"].id)) as s:
        assert await s.get(User, two_tenants["platform_admin"].id) is None


async def test_roles_system_visible_custom_isolated_and_system_immutable(
    app_sessions: Sessions, owner_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a, b = two_tenants["a"], two_tenants["b"]
    async with owner_sessions() as s, s.begin():
        s.add(Role(organization_id=b.id, code="qa_lead", name="QA Lead"))

    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        codes = set(await s.scalars(select(Role.code)))
        assert codes == {"platform_admin", "org_admin", "supervisor", "agent"}  # not B's qa_lead

        s.add(Role(organization_id=a.id, code="qa_lead", name="QA Lead"))  # own custom role: OK
        await s.flush()

        result = await s.execute(
            text("UPDATE roles SET name = 'Owned' WHERE organization_id IS NULL")
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]  # system roles are read-only
        await s.rollback()


async def test_audit_log_is_append_only_and_tenant_scoped(
    app_sessions: Sessions, two_tenants: dict[str, Any]
) -> None:
    a, b = two_tenants["a"], two_tenants["b"]
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s, s.begin():
        s.add(AuditLog(organization_id=a.id, action="test.event"))

    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        s.add(AuditLog(organization_id=b.id, action="test.forged"))
        with pytest.raises(ProgrammingError, match="row-level security"):
            await s.flush()

    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        with pytest.raises(DBAPIError, match="permission denied"):
            await s.execute(text("UPDATE audit_logs SET action = 'tampered'"))
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        with pytest.raises(DBAPIError, match="permission denied"):
            await s.execute(text("DELETE FROM audit_logs"))

    async with tenant_session(app_sessions, TenantContext.for_tenant(b.id)) as s:
        assert await s.scalar(select(func.count()).select_from(AuditLog)) == 0


async def test_runtime_role_cannot_disable_rls(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        with pytest.raises(DBAPIError, match="must be owner"):
            await conn.execute(text("ALTER TABLE users DISABLE ROW LEVEL SECURITY"))
