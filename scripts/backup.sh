#!/usr/bin/env bash
# CallMind AI — back up the database and the recordings bucket.
#
#   scripts/backup.sh                 # production stack (.env.production)
#   ENV_FILE=.env COMPOSE_FILE_PATH=infrastructure/docker-compose.yml scripts/backup.sh  # dev
#
# Writes BACKUP_DIR/<UTC time>/ with db.dump (pg_dump custom format), table-counts.txt,
# storage-manifest.json and SHA256SUMS. Recordings go to BACKUP_DIR/storage/, a mirror shared
# by all backups (only new objects are downloaded); each backup keeps its own manifest, so it
# can be restored as it was. Backups older than BACKUP_KEEP_DAYS (default 14) are removed.
# Copy BACKUP_DIR off the server (e.g. rclone or restic to another provider) after each run.
source "$(dirname "$0")/_common.sh"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$BACKUP_DIR/$STAMP"
mkdir -p "$OUT" "$BACKUP_DIR/storage"
chmod 700 "$BACKUP_DIR"

log "database $DB_NAME -> $OUT/db.dump"
table_counts "$DB_NAME" > "$OUT/table-counts.txt"
compose exec -T postgres pg_dump -U postgres -d "$DB_NAME" -Fc --no-comments > "$OUT/db.dump.part"
mv "$OUT/db.dump.part" "$OUT/db.dump"

log "recordings bucket -> $BACKUP_DIR/storage"
backend_cli storage-export /backup/storage
cp "$BACKUP_DIR/storage/manifest.json" "$OUT/storage-manifest.json"

(cd "$OUT" && sha256sum db.dump table-counts.txt storage-manifest.json > SHA256SUMS)
log "done: $OUT ($(du -sh "$OUT" | cut -f1) + storage $(du -sh "$BACKUP_DIR/storage" | cut -f1))"

KEEP="${BACKUP_KEEP_DAYS:-14}"
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20[0-9][0-9][01][0-9][0-3][0-9]T*Z' \
  -mtime "+$KEEP" -print -exec rm -r -- {} + | sed 's/^/removed old backup: /'
