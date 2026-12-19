"""auth lookup functions: narrow SECURITY DEFINER entry points for pre-authentication

Before a user is authenticated the tenant is unknown, so RLS (correctly) hides every row.
These functions are the only cross-tenant read paths. Each returns *routing identifiers only*
(ids and organization), never hashes or profile data; the application then binds the tenant
context and loads the full row through normal RLS-protected queries.

They run as the schema owner (BYPASSRLS), pin ``search_path`` to defeat object-shadowing
attacks, and are executable only by the runtime role (EXECUTE revoked from PUBLIC).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op

from app.core.config import get_settings

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = {
    "auth_find_user_by_email(text)": """
        CREATE FUNCTION auth_find_user_by_email(p_email text)
        RETURNS TABLE (user_id uuid, organization_id uuid, is_platform_admin boolean)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT u.id, u.organization_id, u.is_platform_admin
          FROM users u
          WHERE u.email = lower(trim(p_email)) AND u.deleted_at IS NULL
          LIMIT 1
        $$""",
    "auth_find_session(text)": """
        CREATE FUNCTION auth_find_session(p_token_hash text)
        RETURNS TABLE (session_id uuid, user_id uuid, organization_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT s.id, s.user_id, s.organization_id
          FROM user_sessions s
          WHERE s.refresh_token_hash = p_token_hash
          LIMIT 1
        $$""",
    "auth_find_password_token(text)": """
        CREATE FUNCTION auth_find_password_token(p_token_hash text)
        RETURNS TABLE (token_id uuid, user_id uuid, organization_id uuid)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
          SELECT t.id, t.user_id, t.organization_id
          FROM password_reset_tokens t
          WHERE t.token_hash = p_token_hash
          LIMIT 1
        $$""",
    "audit_log_anonymous(text, text, text, text, jsonb)": """
        CREATE FUNCTION audit_log_anonymous(
          p_action text, p_ip text, p_user_agent text, p_request_id text, p_metadata jsonb)
        RETURNS void
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          -- Only authentication events may be written without a tenant (e.g. a failed login
          -- for an unknown email). Everything else must go through the tenant-scoped path.
          IF p_action !~ '^auth\\.[a-z_]+$' THEN
            RAISE EXCEPTION 'audit_log_anonymous only accepts auth.* actions';
          END IF;
          INSERT INTO audit_logs (id, organization_id, actor_user_id, actor_type, action,
                                  ip_address, user_agent, request_id, metadata, created_at)
          VALUES (gen_random_uuid(), NULL, NULL, 'anonymous', p_action,
                  left(p_ip, 45), left(p_user_agent, 500), left(p_request_id, 128),
                  coalesce(p_metadata, '{}'::jsonb), now());
        END
        $$""",
}


def upgrade() -> None:
    app = get_settings().db_app_user
    for signature, ddl in FUNCTIONS.items():
        op.execute(ddl)
        op.execute(f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC")
        op.execute(f'GRANT EXECUTE ON FUNCTION {signature} TO "{app}"')


def downgrade() -> None:
    for signature in FUNCTIONS:
        op.execute(f"DROP FUNCTION {signature}")
