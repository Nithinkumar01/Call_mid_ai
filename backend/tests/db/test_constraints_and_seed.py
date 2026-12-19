"""Database constraints and reference-data seeds."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.permissions import SYSTEM_ROLE_PERMISSIONS, P
from app.models import Organization, Plan, Subscription, User

Sessions = async_sessionmaker[AsyncSession]


async def _insert(sessions: Sessions, *objs: Any) -> None:
    async with sessions() as s, s.begin():
        s.add_all(objs)


async def test_email_unique_across_tenants_but_reusable_after_soft_delete(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    first = await make_user(a, "same@x.test")
    with pytest.raises(IntegrityError, match="uq_users_email_active"):
        await make_user(b, "same@x.test")
    async with owner_sessions() as s, s.begin():
        await s.execute(
            text("UPDATE users SET deleted_at = now() WHERE id = :id"), {"id": first.id}
        )
    await make_user(b, "same@x.test")  # allowed once the old account is deleted


async def test_email_must_be_lowercase(make_org: Any, make_user: Any) -> None:
    a = await make_org("A")
    with pytest.raises(IntegrityError, match="email_lowercase"):
        await make_user(a, "Mixed@Case.test")


async def test_employee_code_unique_per_org_only(make_org: Any, make_user: Any) -> None:
    a, b = await make_org("A"), await make_org("B")
    await make_user(a, employee_code="E001")
    await make_user(b, employee_code="E001")  # different org: fine
    with pytest.raises(IntegrityError, match="uq_users_org_employee_code"):
        await make_user(a, employee_code="E001")


async def test_platform_admin_and_org_membership_are_exclusive(
    owner_sessions: Sessions, make_org: Any
) -> None:
    a = await make_org("A")
    with pytest.raises(IntegrityError, match="platform_admin_has_no_org"):
        await _insert(owner_sessions, User(email="x@x.test", full_name="X", organization_id=None))
    with pytest.raises(IntegrityError, match="platform_admin_has_no_org"):
        await _insert(
            owner_sessions,
            User(email="y@x.test", full_name="Y", organization_id=a.id, is_platform_admin=True),
        )


async def test_only_one_live_subscription_per_org(owner_sessions: Sessions, make_org: Any) -> None:
    a = await make_org("A")
    async with owner_sessions() as s:
        plan_id = await s.scalar(select(Plan.id).where(Plan.code == "trial"))
    await _insert(owner_sessions, Subscription(organization_id=a.id, plan_id=plan_id))
    with pytest.raises(IntegrityError, match="uq_subscriptions_one_live_per_org"):
        await _insert(
            owner_sessions, Subscription(organization_id=a.id, plan_id=plan_id, status="active")
        )
    # A cancelled subscription does not count as live.
    await _insert(
        owner_sessions,
        Subscription(
            organization_id=a.id,
            plan_id=plan_id,
            status="cancelled",
            cancelled_at=datetime.now(UTC),
        ),
    )


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("slug", "Bad Slug!", "slug_format"),
        ("status", "deleted", "ck_organizations_status"),
        ("industry", "casino", "ck_organizations_industry"),
        ("country", "in", "country_iso2"),
        ("retention_days_audio", 0, "retention_audio"),
    ],
)
async def test_organization_check_constraints(
    owner_sessions: Sessions, field: str, value: Any, constraint: str
) -> None:
    values: dict[str, Any] = {"name": "X", "slug": "valid-slug", field: value}
    with pytest.raises(IntegrityError, match=constraint):
        await _insert(owner_sessions, Organization(**values))


async def test_permissions_in_database_match_application_catalogue(
    owner_sessions: Sessions,
) -> None:
    async with owner_sessions() as s:
        db_codes = set(await s.scalars(text("SELECT code FROM permissions")))
        grants = (
            await s.execute(
                text(
                    "SELECT r.code AS role, p.code AS perm FROM role_permissions rp "
                    "JOIN roles r ON r.id = rp.role_id "
                    "JOIN permissions p ON p.id = rp.permission_id "
                    "WHERE r.is_system"
                )
            )
        ).all()
    assert db_codes == {p.value for p in P}
    by_role: dict[str, set[str]] = {}
    for row in grants:
        by_role.setdefault(row.role, set()).add(row.perm)
    assert by_role == {
        role.value: {p.value for p in perms} for role, perms in SYSTEM_ROLE_PERMISSIONS.items()
    }


def test_role_matrix_matches_requirements() -> None:
    """Spot-check MASTER_REQUIREMENTS §2.1."""
    from app.core.permissions import SystemRole as R

    assert P.PLATFORM_ORGS_MANAGE in SYSTEM_ROLE_PERMISSIONS[R.PLATFORM_ADMIN]
    assert P.PLATFORM_ORGS_MANAGE not in SYSTEM_ROLE_PERMISSIONS[R.ORG_ADMIN]
    assert (
        P.CALLS_READ not in SYSTEM_ROLE_PERMISSIONS[R.PLATFORM_ADMIN]
    )  # no routine content access
    assert P.QA_TEMPLATES_MANAGE in SYSTEM_ROLE_PERMISSIONS[R.ORG_ADMIN]
    assert P.EVALUATIONS_REVIEW in SYSTEM_ROLE_PERMISSIONS[R.SUPERVISOR]
    assert P.USERS_MANAGE not in SYSTEM_ROLE_PERMISSIONS[R.SUPERVISOR]
    assert P.REPORTS_EXPORT not in SYSTEM_ROLE_PERMISSIONS[R.AGENT]
    assert P.EVALUATIONS_REVIEW not in SYSTEM_ROLE_PERMISSIONS[R.AGENT]


async def test_plans_seeded_without_prices(owner_sessions: Sessions) -> None:
    async with owner_sessions() as s:
        plans = {p.code: p for p in await s.scalars(select(Plan))}
    assert set(plans) == {"trial", "starter", "growth", "enterprise"}
    assert all(p.price_monthly_minor is None for p in plans.values())
    assert plans["trial"].trial_days == 14
    assert plans["enterprise"].limits["seats"] is None
