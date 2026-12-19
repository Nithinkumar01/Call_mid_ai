"""Teams and membership (TEAM-01, TEAM-02)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import scoped_service
from app.core.permissions import P
from app.repositories.team import Member
from app.schemas.common import Page, PageParams
from app.schemas.team import (
    TeamCreateRequest,
    TeamDetailResponse,
    TeamListParams,
    TeamMemberRequest,
    TeamMemberResponse,
    TeamResponse,
    TeamUpdateRequest,
)
from app.services.teams import TeamService, TeamView

router = APIRouter(prefix="/teams", tags=["teams"])

reader = scoped_service(TeamService, P.TEAMS_READ)
manager = scoped_service(TeamService, P.TEAMS_MANAGE)


def _member(m: Member) -> TeamMemberResponse:
    return TeamMemberResponse(
        user_id=m.user.id,
        full_name=m.user.full_name,
        email=m.user.email,
        employee_code=m.user.employee_code,
        status=m.user.status,
        role=m.role,
        added_at=m.membership.created_at,
    )


def _summary(v: TeamView) -> TeamResponse:
    t = v.team
    return TeamResponse(
        id=t.id,
        name=t.name,
        description=t.description,
        branch_id=t.branch_id,
        archived_at=t.archived_at,
        created_at=t.created_at,
        updated_at=t.updated_at,
        agent_count=v.agent_count,
        supervisors=[_member(m) for m in v.supervisors],
    )


def _detail(v: TeamView) -> TeamDetailResponse:
    return TeamDetailResponse(
        **_summary(v).model_dump(exclude={"supervisors"}),
        supervisors=[_member(m) for m in v.supervisors],
        agents=[_member(m) for m in v.agents or []],
    )


@router.get("", response_model=Page[TeamResponse])
async def list_teams(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=100),
    filters: TeamListParams = Depends(),
    service: TeamService = Depends(reader),
) -> Page[TeamResponse]:
    """Org admins see every team; supervisors see the teams they supervise."""
    result, views = await service.list(PageParams(page=page, page_size=page_size), filters)
    return Page[TeamResponse](
        items=[_summary(v) for v in views],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
    )


@router.post("", response_model=TeamDetailResponse, status_code=status.HTTP_201_CREATED)
async def create_team(
    body: TeamCreateRequest, service: TeamService = Depends(manager)
) -> TeamDetailResponse:
    return _detail(await service.create(body))


@router.get("/{team_id}", response_model=TeamDetailResponse)
async def get_team(
    team_id: uuid.UUID, service: TeamService = Depends(reader)
) -> TeamDetailResponse:
    return _detail(await service.get(team_id))


@router.patch("/{team_id}", response_model=TeamDetailResponse)
async def update_team(
    team_id: uuid.UUID, body: TeamUpdateRequest, service: TeamService = Depends(manager)
) -> TeamDetailResponse:
    return _detail(await service.update(team_id, body))


@router.post("/{team_id}/archive", response_model=TeamDetailResponse)
async def archive_team(
    team_id: uuid.UUID, service: TeamService = Depends(manager)
) -> TeamDetailResponse:
    """Refused while the team has agents. Supervisor assignments end."""
    return _detail(await service.archive(team_id))


@router.post("/{team_id}/unarchive", response_model=TeamDetailResponse)
async def unarchive_team(
    team_id: uuid.UUID, service: TeamService = Depends(manager)
) -> TeamDetailResponse:
    return _detail(await service.unarchive(team_id))


@router.post("/{team_id}/members", response_model=TeamDetailResponse)
async def add_team_member(
    team_id: uuid.UUID, body: TeamMemberRequest, service: TeamService = Depends(manager)
) -> TeamDetailResponse:
    """Add an agent (moves them from their previous team) or a supervisor."""
    return _detail(await service.add_member(team_id, body.user_id, body.role))


@router.delete("/{team_id}/members/{user_id}", response_model=TeamDetailResponse)
async def remove_team_member(
    team_id: uuid.UUID, user_id: uuid.UUID, service: TeamService = Depends(manager)
) -> TeamDetailResponse:
    return _detail(await service.remove_member(team_id, user_id))
