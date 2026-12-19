"""Teams and team memberships."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Team, TeamMembership, User
from app.models.enums import TeamMemberRole
from app.repositories.base import TenantRepository

AGENT = TeamMemberRole.AGENT.value
SUPERVISOR = TeamMemberRole.SUPERVISOR.value


@dataclass(frozen=True, slots=True)
class TeamRef:
    id: uuid.UUID
    name: str


@dataclass(frozen=True, slots=True)
class Member:
    user: User
    role: str
    membership: TeamMembership


class TeamRepository(TenantRepository[Team]):
    model = Team

    def active(self) -> Select[Team]:
        return self.scoped().where(Team.archived_at.is_(None))

    async def get_active(self, team_id: uuid.UUID) -> Team | None:
        result: Team | None = await self.session.scalar(self.active().where(Team.id == team_id))
        return result


class MembershipRepository:
    """Membership rows are always reached through RLS-protected tables of the current tenant."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def members(self, team_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[Member]]:
        ids = list(team_ids)
        out: dict[uuid.UUID, list[Member]] = {i: [] for i in ids}
        if not ids:
            return out
        rows = await self.session.execute(
            select(TeamMembership, User)
            .join(User, User.id == TeamMembership.user_id)
            .where(TeamMembership.team_id.in_(ids), User.deleted_at.is_(None))
            .order_by(User.full_name, User.id)
        )
        for membership, user in rows:
            out[membership.team_id].append(Member(user, membership.role, membership))
        return out

    async def agent_counts(self, team_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
        ids = list(team_ids)
        if not ids:
            return {}
        rows = await self.session.execute(
            select(TeamMembership.team_id, func.count())
            .join(User, User.id == TeamMembership.user_id)
            .where(
                TeamMembership.team_id.in_(ids),
                TeamMembership.role == AGENT,
                User.deleted_at.is_(None),
            )
            .group_by(TeamMembership.team_id)
        )
        return {team_id: int(count) for team_id, count in rows}

    async def get(self, team_id: uuid.UUID, user_id: uuid.UUID) -> TeamMembership | None:
        result: TeamMembership | None = await self.session.get(TeamMembership, (team_id, user_id))
        return result

    async def primary_teams(self, user_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, TeamRef]:
        ids = list(user_ids)
        if not ids:
            return {}
        rows = await self.session.execute(
            select(TeamMembership.user_id, Team.id, Team.name)
            .join(Team, Team.id == TeamMembership.team_id)
            .where(TeamMembership.user_id.in_(ids), TeamMembership.role == AGENT)
        )
        return {user_id: TeamRef(team_id, name) for user_id, team_id, name in rows}

    async def set_agent_team(
        self,
        organization_id: uuid.UUID,
        user_id: uuid.UUID,
        team_id: uuid.UUID | None,
        added_by: uuid.UUID | None,
    ) -> uuid.UUID | None:
        """Make ``team_id`` the agent's only primary team (None removes it). Returns the old one."""
        previous = await self.session.scalar(
            select(TeamMembership.team_id).where(
                TeamMembership.user_id == user_id, TeamMembership.role == AGENT
            )
        )
        if previous == team_id:
            return previous
        if previous is not None:
            await self.session.execute(
                delete(TeamMembership).where(
                    TeamMembership.user_id == user_id, TeamMembership.role == AGENT
                )
            )
        if team_id is not None:
            # A user can't be both agent and supervisor of the same team.
            await self.session.execute(
                delete(TeamMembership).where(
                    TeamMembership.user_id == user_id, TeamMembership.team_id == team_id
                )
            )
            self.session.add(
                TeamMembership(
                    organization_id=organization_id,
                    team_id=team_id,
                    user_id=user_id,
                    role=AGENT,
                    added_by_id=added_by,
                )
            )
        await self.session.flush()
        return previous

    async def remove(self, team_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        result = await self.session.execute(
            delete(TeamMembership).where(
                TeamMembership.team_id == team_id, TeamMembership.user_id == user_id
            )
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def remove_role(self, user_id: uuid.UUID, role: str) -> list[uuid.UUID]:
        """Drop every membership of ``user_id`` with ``role``. Returns the affected team ids."""
        result = await self.session.execute(
            delete(TeamMembership)
            .where(TeamMembership.user_id == user_id, TeamMembership.role == role)
            .returning(TeamMembership.team_id)
        )
        return list(result.scalars())

    async def remove_supervisors(self, team_id: uuid.UUID) -> int:
        result = await self.session.execute(
            delete(TeamMembership).where(
                TeamMembership.team_id == team_id, TeamMembership.role == SUPERVISOR
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]

    async def supervised_scope(
        self, supervisor_id: uuid.UUID
    ) -> tuple[frozenset[uuid.UUID], frozenset[uuid.UUID]]:
        """(active teams the user supervises, agents of those teams)."""
        teams = frozenset(
            await self.session.scalars(
                select(TeamMembership.team_id)
                .join(Team, Team.id == TeamMembership.team_id)
                .where(
                    TeamMembership.user_id == supervisor_id,
                    TeamMembership.role == SUPERVISOR,
                    Team.archived_at.is_(None),
                )
            )
        )
        if not teams:
            return teams, frozenset()
        agents = frozenset(
            await self.session.scalars(
                select(TeamMembership.user_id).where(
                    TeamMembership.team_id.in_(teams), TeamMembership.role == AGENT
                )
            )
        )
        return teams, agents
