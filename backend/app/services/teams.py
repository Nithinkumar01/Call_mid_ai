"""Teams: create, update, archive and membership (TEAM-01, TEAM-02).

Rules:
- An agent (system role ``agent``) has at most one primary team. Adding an agent to a team moves
  them from their previous team.
- A supervisor (system role ``supervisor`` or ``org_admin``) can supervise many teams.
- Supervisors see only the teams they supervise (data scope TEAM); agents see no teams.
- A team with agents can't be archived; its supervisor assignments end when it is archived.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, UnprocessableError
from app.core.permissions import SystemRole
from app.core.principal import Principal
from app.models import Team, TeamMembership, User
from app.repositories.auth import RoleRepository
from app.repositories.base import Paginated, escape_like
from app.repositories.organization import BranchRepository
from app.repositories.team import AGENT, SUPERVISOR, Member, MembershipRepository, TeamRepository
from app.repositories.user import UserRepository
from app.schemas.common import PageParams
from app.schemas.team import TeamCreateRequest, TeamListParams, TeamUpdateRequest
from app.services.audit import AuditService, RequestMeta

SUPERVISING_ROLES = frozenset({SystemRole.SUPERVISOR.value, SystemRole.ORG_ADMIN.value})


@dataclass(frozen=True, slots=True)
class TeamView:
    team: Team
    agent_count: int
    supervisors: list[Member]
    agents: list[Member] | None = None


class TeamService:
    def __init__(self, session: AsyncSession, meta: RequestMeta, principal: Principal) -> None:
        if principal.organization_id is None:
            raise PermissionDeniedError("Teams are only available inside an organization.")
        self.session = session
        self.principal = principal
        self.org_id: uuid.UUID = principal.organization_id
        self.teams = TeamRepository(session)
        self.memberships = MembershipRepository(session)
        self.audit = AuditService(session, meta)

    # --- Queries --------------------------------------------------------------------------------

    def _scope(self) -> list[ColumnElement[bool]]:
        visible = self.principal.visible_team_ids()
        return [] if visible is None else [Team.id.in_(visible)]

    async def _views(self, teams: list[Team], *, with_agents: bool = False) -> list[TeamView]:
        ids = [t.id for t in teams]
        counts = await self.memberships.agent_counts(ids)
        members = await self.memberships.members(ids)
        return [
            TeamView(
                team=t,
                agent_count=counts.get(t.id, 0),
                supervisors=[m for m in members[t.id] if m.role == SUPERVISOR],
                agents=[m for m in members[t.id] if m.role == AGENT] if with_agents else None,
            )
            for t in teams
        ]

    async def list(
        self, page: PageParams, params: TeamListParams
    ) -> tuple[Paginated[Team], list[TeamView]]:
        filters = self._scope()
        if params.status == "active":
            filters.append(Team.archived_at.is_(None))
        elif params.status == "archived":
            filters.append(Team.archived_at.is_not(None))
        if params.branch_id:
            filters.append(Team.branch_id == params.branch_id)
        if params.q:
            pattern = f"%{escape_like(params.q)}%"
            filters.append(
                or_(
                    Team.name.ilike(pattern, escape="\\"),
                    Team.description.ilike(pattern, escape="\\"),
                )
            )
        result = await self.teams.list(page, *filters, order_by=(Team.name, Team.id))
        return result, await self._views(result.items)

    async def _get_visible(self, team_id: uuid.UUID, *, for_update: bool = False) -> Team:
        team = await self.teams.get(team_id)
        visible = self.principal.visible_team_ids()
        if team is None or (visible is not None and team.id not in visible):
            raise NotFoundError("Team not found.")
        if for_update:
            await self.session.refresh(team, with_for_update=True)
        return team

    async def get(self, team_id: uuid.UUID) -> TeamView:
        team = await self._get_visible(team_id)
        return (await self._views([team], with_agents=True))[0]

    # --- Commands -------------------------------------------------------------------------------

    async def create(self, req: TeamCreateRequest) -> TeamView:
        if req.branch_id is not None:
            await self._ensure_branch(req.branch_id)
        team = Team(name=req.name, description=req.description, branch_id=req.branch_id)
        try:
            await self.teams.add(team)
        except IntegrityError as exc:
            await self.session.rollback()
            raise _team_conflict(exc) from exc
        self._audit("team.created", team.id, {"name": team.name})
        await self.session.commit()
        return await self.get(team.id)

    async def update(self, team_id: uuid.UUID, req: TeamUpdateRequest) -> TeamView:
        team = await self._get_visible(team_id, for_update=True)
        changes = req.model_dump(exclude_unset=True)
        if "name" in changes and changes["name"] is None:
            raise UnprocessableError("name cannot be empty.")
        if changes.get("branch_id") is not None:
            await self._ensure_branch(changes["branch_id"])
        for key, value in changes.items():
            setattr(team, key, value)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise _team_conflict(exc) from exc
        self._audit("team.updated", team.id, {"fields": sorted(changes)})
        await self.session.commit()
        return await self.get(team.id)

    async def archive(self, team_id: uuid.UUID) -> TeamView:
        team = await self._get_visible(team_id, for_update=True)
        if team.archived_at is not None:
            return await self.get(team.id)
        agents = (await self.memberships.agent_counts([team.id])).get(team.id, 0)
        if agents:
            raise ConflictError(
                "Move this team's agents to another team before archiving it.",
                code="team_not_empty",
                details={"agents": agents},
            )
        removed = await self.memberships.remove_supervisors(team.id)
        team.archived_at = datetime.now(UTC)
        self._audit("team.archived", team.id, {"supervisors_removed": removed})
        await self.session.commit()
        return await self.get(team.id)

    async def unarchive(self, team_id: uuid.UUID) -> TeamView:
        team = await self._get_visible(team_id, for_update=True)
        if team.archived_at is None:
            return await self.get(team.id)
        team.archived_at = None
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise _team_conflict(exc) from exc
        self._audit("team.unarchived", team.id, {})
        await self.session.commit()
        return await self.get(team.id)

    async def add_member(self, team_id: uuid.UUID, user_id: uuid.UUID, role: str) -> TeamView:
        team = await self._get_visible(team_id, for_update=True)
        if team.archived_at is not None:
            raise ConflictError("This team is archived.", code="team_archived")
        user = await UserRepository(self.session).get(user_id)
        if user is None:
            raise UnprocessableError("The selected employee does not exist.", code="invalid_user")
        await self._ensure_role_fits(user, role)

        existing = await self.memberships.get(team.id, user.id)
        if existing is not None:
            if existing.role == role:
                return await self.get(team.id)
            raise ConflictError(
                f"This employee is already a {existing.role} of the team.", code="already_member"
            )

        details: dict[str, Any] = {"user_id": str(user.id), "role": role}
        try:
            if role == AGENT:
                previous = await self.memberships.set_agent_team(
                    self.org_id, user.id, team.id, self.principal.user_id
                )
                if previous is not None:
                    details["moved_from_team_id"] = str(previous)
            else:
                self.session.add(
                    TeamMembership(
                        organization_id=self.org_id,
                        team_id=team.id,
                        user_id=user.id,
                        role=SUPERVISOR,
                        added_by_id=self.principal.user_id,
                    )
                )
                await self.session.flush()
        except IntegrityError as exc:
            # Another request assigned this employee at the same moment.
            await self.session.rollback()
            raise ConflictError(
                "This employee's team changed at the same time. Reload and try again.",
                code="concurrent_update",
            ) from exc
        self._audit("team.member_added", team.id, details)
        await self.session.commit()
        return await self.get(team.id)

    async def remove_member(self, team_id: uuid.UUID, user_id: uuid.UUID) -> TeamView:
        team = await self._get_visible(team_id, for_update=True)
        membership = await self.memberships.get(team.id, user_id)
        if membership is None:
            raise NotFoundError("This employee is not a member of the team.")
        role = membership.role
        await self.memberships.remove(team.id, user_id)
        self._audit("team.member_removed", team.id, {"user_id": str(user_id), "role": role})
        await self.session.commit()
        return await self.get(team.id)

    # --- Helpers --------------------------------------------------------------------------------

    async def _ensure_branch(self, branch_id: uuid.UUID) -> None:
        if await BranchRepository(self.session).get(branch_id) is None:
            raise UnprocessableError("The selected branch does not exist.", code="invalid_branch")

    async def _ensure_role_fits(self, user: User, role: str) -> None:
        roles = set((await RoleRepository(self.session).role_codes_for_users([user.id]))[user.id])
        if role == AGENT and SystemRole.AGENT.value not in roles:
            raise UnprocessableError(
                "Only employees with the Agent role can be team agents.",
                code="member_role_mismatch",
            )
        if role == SUPERVISOR and not roles & SUPERVISING_ROLES:
            raise UnprocessableError(
                "Only supervisors and organization admins can supervise a team.",
                code="member_role_mismatch",
            )

    def _audit(self, action: str, team_id: uuid.UUID, details: dict[str, Any]) -> None:
        self.audit.record(
            action,
            organization_id=self.org_id,
            actor_user_id=self.principal.user_id,
            resource_type="team",
            resource_id=team_id,
            details=details,
        )


def _team_conflict(exc: IntegrityError) -> ConflictError:
    if "uq_teams_org_name_active" in str(exc.orig):
        return ConflictError(
            "An active team with this name already exists.", code="team_name_taken"
        )
    return ConflictError()
