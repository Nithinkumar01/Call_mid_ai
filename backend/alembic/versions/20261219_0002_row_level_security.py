"""row-level security: tenant isolation policies and runtime-role privileges

Every tenant-owned table gets ENABLE + FORCE ROW LEVEL SECURITY and a policy that only exposes
rows of the organization set in the transaction-local setting ``app.current_org_id``. When the
setting is absent the helper returns NULL, the comparison is never true, and **zero rows** are
visible — the system fails closed.

Platform super-admin requests set ``app.is_platform_admin = 'on'``.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

from app.core.config import get_settings

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Tables with a NOT NULL or NULLable organization_id, protected by the standard tenant policy.
TENANT_TABLES = (
    "subscriptions",
    "branches",
    "users",
    "user_roles",
    "user_sessions",
    "password_reset_tokens",
)
# Global reference data: readable by the runtime role, writable only by migrations.
REFERENCE_TABLES = ("plans", "permissions", "role_permissions")

CURRENT_ORG = "(SELECT app_current_org_id())"
IS_PLATFORM = "(SELECT app_is_platform_admin())"
TENANT_EXPR = f"(organization_id = {CURRENT_ORG} OR {IS_PLATFORM})"


def _app_role() -> str:
    return get_settings().db_app_user


def _run(sql: str) -> None:
    """Execute a block of ';'-terminated statements one by one (asyncpg allows one per call)."""
    for statement in (part.strip() for part in sql.split(";\n")):
        if statement:
            op.execute(statement.rstrip(";"))


def upgrade() -> None:
    app = _app_role()

    _run(
        """
        CREATE FUNCTION app_current_org_id() RETURNS uuid
        LANGUAGE sql STABLE AS
        $$ SELECT NULLIF(current_setting('app.current_org_id', true), '')::uuid $$;

        CREATE FUNCTION app_is_platform_admin() RETURNS boolean
        LANGUAGE sql STABLE AS
        $$ SELECT coalesce(current_setting('app.is_platform_admin', true), '') = 'on' $$;

        COMMENT ON FUNCTION app_current_org_id() IS
          'Tenant of the current transaction (SET LOCAL app.current_org_id). NULL = no tenant.';
        COMMENT ON FUNCTION app_is_platform_admin() IS
          'True when the current transaction runs as a platform super admin.';
"""
    )

    # organizations: a tenant sees only its own row.
    _run(
        f"""
        ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE organizations FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON organizations
          USING (id = {CURRENT_ORG} OR {IS_PLATFORM})
          WITH CHECK (id = {CURRENT_ORG} OR {IS_PLATFORM});
        """
    )

    for table in TENANT_TABLES:
        _run(
            f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY tenant_isolation ON {table}
              USING {TENANT_EXPR}
              WITH CHECK {TENANT_EXPR};
            """
        )

    # roles: system roles (organization_id IS NULL) are readable by everyone but writable by
    # no tenant; organization-defined roles follow the tenant policy.
    _run(
        f"""
        ALTER TABLE roles ENABLE ROW LEVEL SECURITY;
        ALTER TABLE roles FORCE ROW LEVEL SECURITY;
        CREATE POLICY system_roles_read ON roles FOR SELECT
          USING (organization_id IS NULL);
        CREATE POLICY tenant_isolation ON roles
          USING {TENANT_EXPR}
          WITH CHECK {TENANT_EXPR};
        """
    )

    # audit_logs: append-only. Read and insert within the tenant; never update or delete.
    _run(
        f"""
        ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_read ON audit_logs FOR SELECT USING {TENANT_EXPR};
        CREATE POLICY tenant_insert ON audit_logs FOR INSERT WITH CHECK {TENANT_EXPR};
        REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM "{app}";
        """
    )

    for table in REFERENCE_TABLES:
        op.execute(f'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON {table} FROM "{app}"')

    # The runtime role must never be able to tamper with migration state.
    op.execute(f'REVOKE ALL ON alembic_version FROM "{app}"')


def downgrade() -> None:
    app = _app_role()
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON alembic_version TO "{app}"')
    for table in REFERENCE_TABLES:
        op.execute(f'GRANT INSERT, UPDATE, DELETE ON {table} TO "{app}"')

    _run(
        f"""
        GRANT UPDATE, DELETE ON audit_logs TO "{app}";
        DROP POLICY tenant_insert ON audit_logs;
        DROP POLICY tenant_read ON audit_logs;
        ALTER TABLE audit_logs NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE audit_logs DISABLE ROW LEVEL SECURITY;

        DROP POLICY tenant_isolation ON roles;
        DROP POLICY system_roles_read ON roles;
        ALTER TABLE roles NO FORCE ROW LEVEL SECURITY;
        ALTER TABLE roles DISABLE ROW LEVEL SECURITY;
        """
    )
    for table in (*TENANT_TABLES, "organizations"):
        _run(
            f"""
            DROP POLICY tenant_isolation ON {table};
            ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;
            ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;
            """
        )
    op.execute("DROP FUNCTION app_is_platform_admin()")
    op.execute("DROP FUNCTION app_current_org_id()")
