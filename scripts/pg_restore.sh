#!/usr/bin/env bash
# Restore a pg_dump custom-format (-Fc) backup into the running Postgres.
# Usage: ./scripts/pg_restore.sh [--yes] backups/aether-YYYYmmdd-HHMMSS.dump
#
# What it does:
#   1. (destructive, confirmed) DROP SCHEMA public CASCADE; CREATE SCHEMA public;
#   2. pg_restore --no-owner --exit-on-error (custom-format archive)
# What it does NOT do: it never runs Django migrate / activate for you — those
# need the app environment and are printed as post-steps below.
set -euo pipefail

ASSUME_YES=0
ARGS=()
for arg in "$@"; do
  case "$arg" in
    --yes) ASSUME_YES=1 ;;
    *) ARGS+=("$arg") ;;
  esac
done
[ ${#ARGS[@]} -ge 1 ] || { echo "usage: pg_restore.sh [--yes] <backup.dump>"; exit 1; }
DUMP="${ARGS[0]}"
[ -f "$DUMP" ] || { echo "no such file: $DUMP"; exit 1; }

DROP_SQL="DROP SCHEMA public CASCADE; CREATE SCHEMA public;"

confirm() {
  if [ "$ASSUME_YES" -eq 1 ]; then
    echo "!!! --yes given: dropping the public schema without prompting."
    return 0
  fi
  if [ -t 0 ]; then
    printf 'About to DROP SCHEMA public on "%s" and restore %s.\n' \
      "${POSTGRES_DB:-aether}" "$DUMP"
    printf 'All current data will be lost. Continue? [y/N] '
    read -r answer
    case "$answer" in
      y|Y|yes|YES) return 0 ;;
      *) echo "aborted"; exit 1 ;;
    esac
  else
    echo "Refusing to drop the public schema without --yes (no tty for confirmation)." >&2
    exit 1
  fi
}

confirm

if docker compose ps postgres >/dev/null 2>&1 && docker compose exec -T postgres pg_isready -q; then
  docker compose exec -T postgres psql -U "${POSTGRES_USER:-aether}" -d "${POSTGRES_DB:-aether}" \
    -v ON_ERROR_STOP=1 -c "$DROP_SQL"
  # custom-format archive: --no-owner keeps the dump's original owners out;
  # --exit-on-error aborts instead of ploughing through broken objects.
  # (--clean/--if-exists are intentionally NOT used: the schema was just dropped.)
  docker compose exec -T postgres pg_restore -U "${POSTGRES_USER:-aether}" \
    -d "${POSTGRES_DB:-aether}" --no-owner --exit-on-error < "$DUMP"
else
  PGPASSWORD="${POSTGRES_PASSWORD:-}" psql \
    -h "${POSTGRES_HOST:-localhost}" -p "${POSTGRES_PORT:-5432}" \
    -U "${POSTGRES_USER:-aether}" -d "${POSTGRES_DB:-aether}" \
    -v ON_ERROR_STOP=1 -c "$DROP_SQL"
  PGPASSWORD="${POSTGRES_PASSWORD:-}" pg_restore \
    -h "${POSTGRES_HOST:-localhost}" -p "${POSTGRES_PORT:-5432}" \
    -U "${POSTGRES_USER:-aether}" -d "${POSTGRES_DB:-aether}" \
    --no-owner --exit-on-error "$DUMP"
fi

echo "restore complete. Post-steps (run inside the app environment):"
echo "  python backend/manage.py migrate --noinput     # replay migrations newer than the dump"
echo "  verify with: curl -s http://localhost:8080/healthz"
