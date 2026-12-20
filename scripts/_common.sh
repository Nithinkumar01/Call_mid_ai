# Shared by backup.sh and restore.sh. Defaults target the production stack; for the
# development stack run with:  ENV_FILE=.env COMPOSE_FILE_PATH=infrastructure/docker-compose.yml
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
ENV_FILE="${ENV_FILE:-.env.production}"
COMPOSE_FILE_PATH="${COMPOSE_FILE_PATH:-infrastructure/docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-$ROOT/backups}"
[ -f "$ENV_FILE" ] || { echo "env file $ENV_FILE not found" >&2; exit 1; }
export CALLMIND_ENV_FILE="$(realpath "$ENV_FILE")"

compose() { docker compose -f "$COMPOSE_FILE_PATH" --env-file "$ENV_FILE" "$@"; }

# Reads one non-secret setting (a name, never a password) from the env file.
setting() {
  local v
  v="$(grep -E "^$1=" "$ENV_FILE" | tail -1 | cut -d= -f2- | sed -E 's/[[:space:]]+#.*$//; s/^"(.*)"$/\1/')"
  echo "${v:-$2}"
}
DB_NAME="$(setting DB_NAME callmind)"
DB_OWNER_USER="$(setting DB_OWNER_USER callmind_owner)"
DB_APP_USER="$(setting DB_APP_USER callmind_app)"

psql_super() { compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -X -q "$@"; }

# Exact row count of every table: "table|count" lines, sorted (superuser, so RLS is not applied).
table_counts() {
  psql_super -d "$1" -At -F'|' -c "
    SELECT table_name,
           (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I',
             table_name), false, true, '')))[1]::text::bigint
    FROM information_schema.tables
    WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
    ORDER BY table_name"
}

# Runs the backend CLI in a one-off container with BACKUP_DIR mounted at /backup.
backend_cli() {
  compose run --rm --no-deps -T --user "$(id -u):$(id -g)" -v "$BACKUP_DIR:/backup" \
    --entrypoint python bootstrap -m app.cli "$@"
}

log() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
