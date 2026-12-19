"""Teams and team membership (TEAM-01, TEAM-02).

An agent belongs to at most one team (their primary team). A supervisor can supervise many teams.
Both relationships live in ``team_memberships`` with a ``role`` column; a partial unique index
enforces the single primary team for agents.

Composite foreign keys ``(organization_id, …)`` make it impossible, at the database level, to
link a team, user or branch of one organization to another organization.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, CreatedAtMixin, TenantMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import TeamMemberRole, check_in


class Team(UUIDPrimaryKeyMixin, TimestampMixin, TenantMixin, Base):
    __tablename__ = "teams"
    __tenant_index__ = False  # covered by the composite unique constraint below
    __table_args__ = (
        UniqueConstraint("organization_id", "id", name="uq_teams_org_id"),
        ForeignKeyConstraint(
            ["organization_id", "branch_id"],
            ["branches.organization_id", "branches.id"],
            name="fk_teams_branch_same_org",
        ),
        # Names are unique (case-insensitive) among the organization's active teams.
        Index(
            "uq_teams_org_name_active",
            "organization_id",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
    )

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(default=None, index=True)
    archived_at: Mapped[datetime | None] = mapped_column(default=None)


class TeamMembership(CreatedAtMixin, TenantMixin, Base):
    __tablename__ = "team_memberships"
    __tenant_index__ = False  # every lookup goes through team_id or user_id
    __table_args__ = (
        CheckConstraint(check_in("role", TeamMemberRole), name="role"),
        ForeignKeyConstraint(
            ["organization_id", "team_id"],
            ["teams.organization_id", "teams.id"],
            ondelete="CASCADE",
            name="fk_team_memberships_team_same_org",
        ),
        ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["users.organization_id", "users.id"],
            ondelete="CASCADE",
            name="fk_team_memberships_user_same_org",
        ),
        # An agent has exactly one primary team.
        Index(
            "uq_team_memberships_one_team_per_agent",
            "user_id",
            unique=True,
            postgresql_where=text("role = 'agent'"),
        ),
        Index("ix_team_memberships_user", "user_id"),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(String(20))
    added_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
