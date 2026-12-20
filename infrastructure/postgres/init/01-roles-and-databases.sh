#!/usr/bin/env bash
# Runs once, when the Postgres data volume is first initialised.
# Creates two least-privilege roles and the application + test databases:
#   - DB_OWNER_USER : owns the schema, runs Alembic migrations (BYPASSRLS so that
#                     SECURITY DEFINER auth functions can look up rows across tenants).
#   - DB_APP_USER   : used by the API and workers. NOSUPERUSER NOBYPASSRLS, so
#                     PostgreSQL Row-Level Security is always enforced for it.
set -euo pipefail

: "${DB_OWNER_USER:?DB_OWNER_USER is required}"
: "${DB_OWNER_PASSWORD:?DB_OWNER_PASSWORD is required}"
: "${DB_APP_USER:?DB_APP_USER is required}"
: "${DB_APP_PASSWORD:?DB_APP_PASSWORD is required}"
: "${DB_NAME:?DB_NAME is required}"
: "${TEST_DB_NAME:=callmind_test}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v owner="$DB_OWNER_USER" -v owner_pw="$DB_OWNER_PASSWORD" \
  -v app="$DB_APP_USER" -v app_pw="$DB_APP_PASSWORD" <<'SQL'
CREATE ROLE :"owner" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE BYPASSRLS PASSWORD :'owner_pw';
CREATE ROLE :"app"   LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD :'app_pw';
SQL

# Production sets CREATE_TEST_DB=0: only the application database is created.
databases="$DB_NAME"
if [ "${CREATE_TEST_DB:-1}" = "1" ]; then databases="$databases $TEST_DB_NAME"; fi
for db in $databases; do
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
    -v db="$db" -v owner="$DB_OWNER_USER" <<'SQL'
CREATE DATABASE :"db" OWNER :"owner" ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
SQL

  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$db" \
    -v db="$db" -v owner="$DB_OWNER_USER" -v app="$DB_APP_USER" <<'SQL'
GRANT CONNECT, TEMPORARY ON DATABASE :"db" TO :"owner";
GRANT CONNECT ON DATABASE :"db" TO :"app";
ALTER SCHEMA public OWNER TO :"owner";
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"app";
-- Tables created by the owner (i.e. by migrations) are automatically usable by the app role.
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO :"app";
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner" IN SCHEMA public
  GRANT EXECUTE ON FUNCTIONS TO :"app";
SQL
done

echo "CallMind: roles '$DB_OWNER_USER', '$DB_APP_USER' and databases '$DB_NAME', '$TEST_DB_NAME' created."
