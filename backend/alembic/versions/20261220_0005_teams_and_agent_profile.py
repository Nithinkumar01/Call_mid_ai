"""teams, team memberships and agent profile; same-organization composite foreign keys

- ``teams`` and ``team_memberships`` (TEAM-01, TEAM-02), both under the standard tenant RLS
  policy (ENABLE + FORCE), so the RLS coverage test protects them like every other tenant table.
- Agent profile columns on ``users`` (EMP-02): ``languages`` and ``hire_date``.
- ``(organization_id, id)`` unique keys on users, branches and teams, referenced by composite
  foreign keys: the database itself refuses to link a row to a team, user or branch of another
  organization, even if application code had a bug.
- ``users.branch_id`` switches from a plain FK to the composite one. Branches are soft-deleted
  only, so the old ``ON DELETE SET NULL`` never fired.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TENANT_TABLES = ("teams", "team_memberships")
TENANT_EXPR = "(organization_id = (SELECT app_current_org_id()) OR (SELECT app_is_platform_admin()))"


def upgrade() -> None:
    # Composite-key targets first.
    op.create_unique_constraint("uq_branches_org_id", "branches", ["organization_id", "id"])
    op.create_unique_constraint("uq_users_org_id", "users", ["organization_id", "id"])

    op.add_column(
        "users",
        sa.Column(
            "languages",
            sa.ARRAY(sa.String(length=10)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.add_column("users", sa.Column("hire_date", sa.Date(), nullable=True))
    op.create_check_constraint("languages_count", "users", "cardinality(languages) <= 20")
    op.drop_constraint("fk_users_branch_id_branches", "users", type_="foreignkey")
    op.create_foreign_key(
        "fk_users_branch_same_org",
        "users",
        "branches",
        ["organization_id", "branch_id"],
        ["organization_id", "id"],
    )

    op.create_table(
        "teams",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_teams"),
        sa.UniqueConstraint("organization_id", "id", name="uq_teams_org_id"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_teams_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "branch_id"],
            ["branches.organization_id", "branches.id"],
            name="fk_teams_branch_same_org",
        ),
    )
    op.create_index("ix_teams_branch_id", "teams", ["branch_id"])
    op.create_index(
        "uq_teams_org_name_active",
        "teams",
        ["organization_id", sa.literal_column("lower(name)")],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "team_memberships",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("added_by_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("team_id", "user_id", name="pk_team_memberships"),
        sa.CheckConstraint("role IN ('agent', 'supervisor')", name="ck_team_memberships_role"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_team_memberships_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "team_id"],
            ["teams.organization_id", "teams.id"],
            name="fk_team_memberships_team_same_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "user_id"],
            ["users.organization_id", "users.id"],
            name="fk_team_memberships_user_same_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["added_by_id"],
            ["users.id"],
            name="fk_team_memberships_added_by_id_users",
            ondelete="SET NULL",
        ),
    )
    op.create_index("ix_team_memberships_user", "team_memberships", ["user_id"])
    op.create_index(
        "uq_team_memberships_one_team_per_agent",
        "team_memberships",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("role = 'agent'"),
    )

    for table in NEW_TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            f"USING {TENANT_EXPR} WITH CHECK {TENANT_EXPR}"
        )
    # Data fix: organizations registered before this revision got retention defaults (90/365
    # days) above their plan's max_retention_days. Clamp them to the live plan's limit.
    op.execute(
        """
        UPDATE organizations o
           SET retention_days_audio = LEAST(o.retention_days_audio, lim.max_days),
               retention_days_transcript = LEAST(o.retention_days_transcript, lim.max_days)
          FROM (SELECT s.organization_id, (p.limits->>'max_retention_days')::int AS max_days
                  FROM subscriptions s JOIN plans p ON p.id = s.plan_id
                 WHERE s.status IN ('trialing', 'active', 'past_due')
                   AND p.limits ? 'max_retention_days'
                   AND jsonb_typeof(p.limits->'max_retention_days') = 'number') lim
         WHERE lim.organization_id = o.id
        """
    )
    # Runtime-role grants come from the default privileges set up for the owner role
    # (infrastructure/postgres/init): SELECT, INSERT, UPDATE, DELETE — never TRUNCATE.


def downgrade() -> None:
    op.drop_table("team_memberships")
    op.drop_table("teams")
    op.drop_constraint("fk_users_branch_same_org", "users", type_="foreignkey")
    op.create_foreign_key(
        "fk_users_branch_id_branches",
        "users",
        "branches",
        ["branch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint("languages_count", "users", type_="check")
    op.drop_column("users", "hire_date")
    op.drop_column("users", "languages")
    op.drop_constraint("uq_users_org_id", "users", type_="unique")
    op.drop_constraint("uq_branches_org_id", "branches", type_="unique")
