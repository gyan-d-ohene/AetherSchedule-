#!/usr/bin/env bash
# PostgreSQL backup with retention. Runs pg_dump in custom format (-Fc).
# Usage: ./scripts/pg_backup.sh [BACKUP_DIR] [RETENTION_DAYS]
# Retention semantics: backups STRICTLY OLDER than RETENTION_DAYS days are
# deleted (find -mtime +$((RETENTION_DAYS - 1)) = "modified more than
# RETENTION_DAYS days ago"), so RETENTION_DAYS=14 keeps 14 full days.
set -euo pipefail

BACKUP_DIR="${1:-./backups}"
RETENTION_DAYS="${2:-14}"

# find -mtime needs a non-negative offset; RETENTION_DAYS=0 would still keep
# today's dumps.
if ! [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]] || [ "$RETENTION_DAYS" -lt 1 ]; then
  echo "RETENTION_DAYS must be an integer >= 1 (got: $RETENTION_DAYS)" >&2
  exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
OUT="$BACKUP_DIR/aether-$STAMP.dump"

mkdir -p "$BACKUP_DIR"

if docker compose ps postgres >/dev/null 2>&1 && docker compose exec -T postgres pg_isready -q; then
  docker compose exec -T postgres pg_dump -U "${POSTGRES_USER:-aether}" -Fc "${POSTGRES_DB:-aether}" > "$OUT"
else
  echo "pg_dump directly against POSTGRES_HOST"
  PGPASSWORD="${POSTGRES_PASSWORD:-}" pg_dump \
    -h "${POSTGRES_HOST:-localhost}" -p "${POSTGRES_PORT:-5432}" \
    -U "${POSTGRES_USER:-aether}" -Fc "${POSTGRES_DB:-aether}" > "$OUT"
fi

echo "created $OUT ($(du -h "$OUT" | cut -f1))"

# Retention policy: delete dumps modified more than RETENTION_DAYS days ago.
find "$BACKUP_DIR" -name 'aether-*.dump' -mtime +"$((RETENTION_DAYS - 1))" -print -delete
echo "retention: deleted dumps older than $RETENTION_DAYS days"
