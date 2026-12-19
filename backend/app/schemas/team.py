"""Teams and membership (TEAM-01, TEAM-02)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
MemberRole = Literal["agent", "supervisor"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TeamCreateRequest(_Strict):
    name: Name
    description: Description | None = None
    branch_id: uuid.UUID | None = None


class TeamUpdateRequest(_Strict):
    name: Name | None = None
    description: Description | None = None
    branch_id: uuid.UUID | None = None


class TeamMemberRequest(_Strict):
    user_id: uuid.UUID
    role: MemberRole


class TeamMemberResponse(BaseModel):
    user_id: uuid.UUID
    full_name: str
    email: str
    employee_code: str | None
    status: str
    role: MemberRole
    added_at: datetime


class TeamSummary(BaseModel):
    """Reference to a team embedded in other responses."""

    id: uuid.UUID
    name: str


class TeamResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    branch_id: uuid.UUID | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    agent_count: int
    supervisors: list[TeamMemberResponse]


class TeamDetailResponse(TeamResponse):
    agents: list[TeamMemberResponse]


class TeamListParams(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    status: Literal["active", "archived", "all"] = "active"
    branch_id: uuid.UUID | None = None
