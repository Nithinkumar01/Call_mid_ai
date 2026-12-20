#!/usr/bin/env bash
# CallMind AI — restore a backup made by backup.sh.
#
#   scripts/restore.sh --drill BACKUP_DIR/<time>    # safe: restores into a scratch database and
#                                                   # bucket, compares counts, then removes them
#   scripts/restore.sh --replace BACKUP_DIR/<time>  # replaces the live database and recordings
#
# --replace stops the app, drops and recreates the database from db.dump, uploads the
# recordings listed in that backup's manifest, then starts the app (migrations run on start).
source "$(dirname "$0")/_common.sh"

MODE="${1:-}"; SRC="${2:-}"
[[ "$MODE" == "--drill" || "$MODE" == "--replace" ]] && [ -d "$SRC" ] || {
  echo "usage: $0 --drill|--replace <backup folder>" >&2; exit 2; }
SRC="$(realpath "$SRC")"
case "$SRC" in "$(realpath "$BACKUP_DIR")"/*) ;; *)
  echo "the backup folder must be inside BACKUP_DIR ($BACKUP_DIR)" >&2; exit 2;; esac
REL="${SRC#"$(realpath "$BACKUP_DIR")"/}"

log "checking $SRC"
(cd "$SRC" && sha256sum --quiet -c SHA256SUMS)
compose exec -T postgres pg_restore --list < "$SRC/db.dump" > /dev/null

restore_db() {  # $1 = database to (re)create and fill
  # Database-level grants are not in a pg_dump; they match postgres/init.
  psql_super -d postgres -v db="$1" -v owner="$DB_OWNER_USER" -v app="$DB_APP_USER" <<'SQL'
CREATE DATABASE :"db" OWNER :"owner" ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE :"db" TO :"owner";
GRANT CONNECT ON DATABASE :"db" TO :"app";
SQL
  compose exec -T postgres pg_restore -U postgres -d "$1" --exit-on-error --single-transaction \
    < "$SRC/db.dump"
}

if [ "$MODE" == "--drill" ]; then
  DRILL_DB="callmind_restore_drill"
  DRILL_BUCKET="callmind-restore-drill"
  cleanup() {
    log "removing drill database and bucket"
    psql_super -d postgres -c "DROP DATABASE IF EXISTS $DRILL_DB WITH (FORCE)" || true
    backend_cli storage-drop-bucket --bucket "$DRILL_BUCKET" > /dev/null 2>&1 || true
  }
  trap cleanup EXIT
  psql_super -d postgres -c "DROP DATABASE IF EXISTS $DRILL_DB WITH (FORCE)"

  log "restoring database into $DRILL_DB"
  restore_db "$DRILL_DB"
  table_counts "$DRILL_DB" > "$SRC/.drill-counts.txt"
  if diff -u "$SRC/table-counts.txt" "$SRC/.drill-counts.txt"; then
    log "database: all $(wc -l < "$SRC/table-counts.txt") tables have the same row counts"
  else
    log "WARNING: row counts differ (expected only if the app was busy during the backup)"
  fi
  rm -f "$SRC/.drill-counts.txt"
  psql_super -d "$DRILL_DB" -At -c "SELECT 'schema version: ' || version_num FROM alembic_version"
  psql_super -d "$DRILL_DB" -At -c "SELECT 'tables with RLS forced: ' || count(*) FROM pg_class
    WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' AND relforcerowsecurity"
  # The app role keeps its grants, and without a tenant context RLS shows it no calls.
  psql_super -d "$DRILL_DB" -At -c "SET ROLE \"$DB_APP_USER\";
    SELECT 'app role sees calls without tenant context: ' || count(*) FROM calls"

  log "restoring recordings into bucket $DRILL_BUCKET"
  backend_cli storage-import /backup/storage --bucket "$DRILL_BUCKET" \
    --manifest "/backup/$REL/storage-manifest.json"
  backend_cli storage-count --bucket "$DRILL_BUCKET"
  log "drill passed"
  exit 0
fi

read -r -p "This REPLACES database '$DB_NAME' and the recordings with $REL. Type the database name to continue: " ok
[ "$ok" == "$DB_NAME" ] || { echo "aborted" >&2; exit 1; }

log "stopping the app"
compose stop web api worker beat 2>/dev/null || compose stop api worker
log "recreating database $DB_NAME"
psql_super -d postgres -c "DROP DATABASE IF EXISTS \"$DB_NAME\" WITH (FORCE)"
restore_db "$DB_NAME"
log "uploading recordings"
backend_cli storage-import /backup/storage --manifest "/backup/$REL/storage-manifest.json"
log "starting the app"
compose up -d
log "restore complete"
