"""Teams at the database level: same-organization composite keys and the one-team-per-agent rule.

These run as the schema owner (RLS bypassed), proving the database refuses cross-tenant links
even if application code and RLS were both wrong.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenancy import TenantContext, tenant_session
from app.models import Team, TeamMembership

Sessions = async_sessionmaker[AsyncSession]


async def _add(sessions: Sessions, *objs: Any) -> None:
    async with sessions() as s, s.begin():
        s.add_all(objs)


async def test_membership_cannot_link_team_and_user_of_different_orgs(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    team_a = Team(organization_id=a.id, name="Alpha")
    await _add(owner_sessions, team_a)
    user_b = await make_user(b)
    for org_id in (a.id, b.id):  # whichever organization the row claims, one side mismatches
        with pytest.raises(IntegrityError, match="same_org"):
            await _add(
                owner_sessions,
                TeamMembership(
                    organization_id=org_id, team_id=team_a.id, user_id=user_b.id, role="agent"
                ),
            )


async def test_team_and_user_branch_must_be_same_org(
    owner_sessions: Sessions, make_org: Any, make_user: Any, make_branch: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    branch_b = await make_branch(b, "BLR")
    with pytest.raises(IntegrityError, match="fk_teams_branch_same_org"):
        await _add(owner_sessions, Team(organization_id=a.id, name="T", branch_id=branch_b.id))
    with pytest.raises(IntegrityError, match="fk_users_branch_same_org"):
        await make_user(a, branch_id=branch_b.id)


async def test_an_agent_has_one_primary_team_but_supervisors_many(
    owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a = await make_org("A")
    t1, t2 = Team(organization_id=a.id, name="One"), Team(organization_id=a.id, name="Two")
    await _add(owner_sessions, t1, t2)
    agent, sup = await make_user(a), await make_user(a)

    def m(team: Team, user: Any, role: str) -> TeamMembership:
        return TeamMembership(organization_id=a.id, team_id=team.id, user_id=user.id, role=role)

    await _add(owner_sessions, m(t1, agent, "agent"), m(t1, sup, "supervisor"))
    await _add(owner_sessions, m(t2, sup, "supervisor"))
    with pytest.raises(IntegrityError, match="uq_team_memberships_one_team_per_agent"):
        await _add(owner_sessions, m(t2, agent, "agent"))
    with pytest.raises(IntegrityError, match="ck_team_memberships_role"):
        await _add(owner_sessions, m(t2, agent, "boss"))


async def test_team_names_unique_case_insensitively_among_active(
    owner_sessions: Sessions, make_org: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    await _add(owner_sessions, Team(organization_id=a.id, name="Sales"))
    with pytest.raises(IntegrityError, match="uq_teams_org_name_active"):
        await _add(owner_sessions, Team(organization_id=a.id, name="SALES"))
    await _add(owner_sessions, Team(organization_id=b.id, name="Sales"))  # other org: fine


async def test_teams_are_tenant_isolated_for_the_runtime_role(
    app_sessions: Sessions, owner_sessions: Sessions, make_org: Any, make_user: Any
) -> None:
    a, b = await make_org("A"), await make_org("B")
    team_b = Team(organization_id=b.id, name="Hidden")
    await _add(owner_sessions, team_b)
    user_b = await make_user(b)
    await _add(
        owner_sessions,
        TeamMembership(organization_id=b.id, team_id=team_b.id, user_id=user_b.id, role="agent"),
    )
    async with tenant_session(app_sessions, TenantContext.for_tenant(a.id)) as s:
        assert (await s.scalars(select(Team))).all() == []
        assert (await s.scalars(select(TeamMembership))).all() == []
        assert await s.get(Team, team_b.id) is None
