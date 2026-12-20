"""Structural guards: these fail automatically if a future table forgets tenant protection."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.models import Base

# platform_settings: global AI configuration, no secrets; RLS lets tenants read but never
# write it (tests/db/test_transcript_constraints.py proves that).
GLOBAL_TABLES = {
    "plans",
    "permissions",
    "role_permissions",
    "alembic_version",
    "platform_settings",
}


async def test_every_table_with_organization_id_has_forced_rls_and_a_policy(
    owner_engine: AsyncEngine,
) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                           (SELECT count(*) FROM pg_policies p WHERE p.tablename = c.relname)
                    FROM pg_class c
                    WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
                      AND (c.relname = 'organizations' OR EXISTS (
                            SELECT 1 FROM information_schema.columns col
                            WHERE col.table_schema = 'public' AND col.table_name = c.relname
                              AND col.column_name = 'organization_id'))
                    """
                )
            )
        ).all()
    assert rows, "expected tenant tables"
    unprotected = [r[0] for r in rows if not (r[1] and r[2] and r[3] > 0)]
    assert unprotected == [], f"tables missing ENABLE/FORCE RLS or a policy: {unprotected}"


def test_every_model_is_either_tenant_scoped_or_explicitly_global() -> None:
    for table in Base.metadata.sorted_tables:
        if table.name in GLOBAL_TABLES or table.name == "organizations":
            continue
        assert "organization_id" in table.c, (
            f"{table.name} has no organization_id; add it or list it in GLOBAL_TABLES deliberately"
        )


async def test_runtime_role_cannot_bypass_rls(
    owner_engine: AsyncEngine, settings: Settings
) -> None:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb "
                    "FROM pg_roles WHERE rolname = :r"
                ),
                {"r": settings.db_app_user},
            )
        ).one()
        owned = await conn.scalar(
            text("SELECT count(*) FROM pg_tables WHERE tableowner = :r"),
            {"r": settings.db_app_user},
        )
    assert tuple(row) == (False, False, False, False)
    assert owned == 0, "the runtime role must not own tables (owners can disable RLS)"


async def test_runtime_role_privileges(owner_engine: AsyncEngine, settings: Settings) -> None:
    def has(table: str, privilege: str) -> str:
        return f"has_table_privilege('{settings.db_app_user}', '{table}', '{privilege}')"

    checks = {
        "audit_insert": has("audit_logs", "INSERT"),
        "audit_update": has("audit_logs", "UPDATE"),
        "audit_delete": has("audit_logs", "DELETE"),
        "plans_select": has("plans", "SELECT"),
        "plans_update": has("plans", "UPDATE"),
        "permissions_insert": has("permissions", "INSERT"),
        "alembic_select": has("alembic_version", "SELECT"),
        "users_truncate": has("users", "TRUNCATE"),
        "users_update": has("users", "UPDATE"),
    }
    sql = "SELECT " + ", ".join(f"{expr} AS {name}" for name, expr in checks.items())
    async with owner_engine.connect() as conn:
        result = (await conn.execute(text(sql))).mappings().one()
    assert dict(result) == {
        "audit_insert": True,
        "audit_update": False,  # append-only
        "audit_delete": False,
        "plans_select": True,
        "plans_update": False,  # reference data is migration-managed
        "permissions_insert": False,
        "alembic_select": False,
        "users_truncate": False,  # TRUNCATE ignores RLS, so it is never granted
        "users_update": True,
    }


AUTH_FUNCTIONS = {
    "auth_find_user_by_email",
    "auth_find_session",
    "auth_find_password_token",
    "audit_log_anonymous",
}


async def test_security_definer_functions_are_locked_down(
    owner_engine: AsyncEngine, settings: Settings
) -> None:
    """The only RLS-bypassing code paths: pinned search_path, executable by the app role only."""
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    """
                    SELECT p.proname, p.proconfig,
                           has_function_privilege(:app, p.oid, 'EXECUTE') AS app_exec,
                           has_function_privilege('public', p.oid, 'EXECUTE') AS public_exec
                    FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                    WHERE n.nspname = 'public' AND p.prosecdef
                    """
                ),
                {"app": settings.db_app_user},
            )
        ).all()
    found = {r.proname: r for r in rows}
    # Every SECURITY DEFINER function is a known, reviewed one.
    assert set(found) == AUTH_FUNCTIONS
    for name, row in found.items():
        assert row.app_exec, name
        assert not row.public_exec, name
        assert any(c.startswith("search_path=") for c in row.proconfig or []), name


async def test_anonymous_audit_function_only_accepts_auth_actions(
    app_engine: AsyncEngine,
) -> None:
    async with app_engine.connect() as conn:
        with pytest.raises(DBAPIError):
            await conn.execute(
                text("SELECT audit_log_anonymous('user.deleted', NULL, NULL, NULL, '{}'::jsonb)")
            )
