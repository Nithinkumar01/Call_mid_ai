"""The authenticated caller and the data scope that follows from their roles.

Permissions answer *what* the caller may do; the data scope answers *which records*:

* ``platform``      — platform super admin (platform endpoints only).
* ``organization``  — org admins: every record in their organization.
* ``team``          — supervisors: records of the teams they supervise.
* ``own``           — agents: only their own records.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from app.core.permissions import SystemRole
from app.core.tenancy import TenantContext


class DataScope(StrEnum):
    PLATFORM = "platform"
    ORGANIZATION = "organization"
    TEAM = "team"
    OWN = "own"


def scope_for_roles(roles: frozenset[str], *, is_platform_admin: bool) -> DataScope:
    if is_platform_admin:
        return DataScope.PLATFORM
    if SystemRole.ORG_ADMIN.value in roles:
        return DataScope.ORGANIZATION
    if SystemRole.SUPERVISOR.value in roles:
        return DataScope.TEAM
    return DataScope.OWN


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    organization_id: uuid.UUID | None
    session_id: uuid.UUID
    email: str
    full_name: str
    is_platform_admin: bool
    roles: frozenset[str]
    permissions: frozenset[str]
    # TEAM scope only: the active teams the supervisor supervises and the agents in them.
    # Loaded per request, so a change of team assignment applies on the next request.
    supervised_team_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)
    team_member_ids: frozenset[uuid.UUID] = field(default_factory=frozenset)

    @property
    def scope(self) -> DataScope:
        return scope_for_roles(self.roles, is_platform_admin=self.is_platform_admin)

    @property
    def tenant(self) -> TenantContext:
        if self.is_platform_admin:
            return TenantContext.for_platform_admin(self.user_id)
        assert self.organization_id is not None
        return TenantContext.for_tenant(self.organization_id, self.user_id)

    def has(self, *permissions: str) -> bool:
        return all(p in self.permissions for p in permissions)

    def visible_team_ids(self) -> frozenset[uuid.UUID] | None:
        """Teams the principal may see; ``None`` means every team of the organization."""
        scope = self.scope
        if scope is DataScope.ORGANIZATION:
            return None
        if scope is DataScope.TEAM:
            return self.supervised_team_ids
        return frozenset()

    def visible_user_ids(self) -> frozenset[uuid.UUID] | None:
        """``None`` means "no restriction within the organization"."""
        scope = self.scope
        if scope is DataScope.ORGANIZATION:
            return None
        if scope is DataScope.TEAM:
            return self.team_member_ids | {self.user_id}
        return frozenset({self.user_id})
