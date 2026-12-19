"""Employee (user) management schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, StringConstraints, field_validator

from app.core.permissions import SystemRole

AssignableRole = Literal["org_admin", "supervisor", "agent"]
ASSIGNABLE_ROLES: frozenset[str] = frozenset({
    SystemRole.ORG_ADMIN.value, SystemRole.SUPERVISOR.value, SystemRole.AGENT.value,
})  # fmt: skip

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Phone = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9 ()-]{6,32}$")]
EmployeeCode = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9._-]{1,50}$")
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserCreateRequest(_StrictModel):
    email: EmailStr
    full_name: Name
    role: AssignableRole
    phone: Phone | None = None
    employee_code: EmployeeCode | None = None
    branch_id: uuid.UUID | None = None

    @field_validator("email")
    @classmethod
    def _lower(cls, value: str) -> str:
        return value.strip().lower()


class UserUpdateRequest(_StrictModel):
    full_name: Name | None = None
    phone: Phone | None = None
    employee_code: EmployeeCode | None = None
    branch_id: uuid.UUID | None = None


class UserRolesRequest(_StrictModel):
    roles: list[AssignableRole] = Field(min_length=1, max_length=3)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    phone: str | None
    employee_code: str | None
    branch_id: uuid.UUID | None
    status: str
    roles: list[str]
    last_login_at: datetime | None
    created_at: datetime
    updated_at: datetime


class UserListParams(BaseModel):
    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    status: Literal["invited", "active", "disabled"] | None = None
    role: AssignableRole | None = None
    branch_id: uuid.UUID | None = None
