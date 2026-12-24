#!/usr/bin/env bash
# Wait for PostgreSQL + Redis, run migrations (django container only),
# optionally seed non-user data, then exec the service command.
set -euo pipefail

# Load process configuration from the bootstrap store
# (gitignored, chmod 600). Real environment variables still win.
python - <<'PY' || echo "bootstrap store unavailable — continuing on env vars"
from aether_shared.bootstrap_store import load_bootstrap
load_bootstrap(apply_to_environ=True)
PY

python - <<'PY'
import os, sys, time
import psycopg

host = os.environ.get("POSTGRES_HOST", "postgres")
port = int(os.environ.get("POSTGRES_PORT", "5432"))
kwargs = {}
if host.startswith("/"):
    kwargs["host"] = host          # unix socket directory
    dbname = os.environ.get("POSTGRES_DB", "aether")
    user = os.environ.get("POSTGRES_USER", "aether")
    dsn = f"dbname={dbname} user={user} host={host}"
else:
    dsn = (f"host={host} port={port} dbname={os.environ.get('POSTGRES_DB','aether')} "
           f"user={os.environ.get('POSTGRES_USER','aether')} password={os.environ.get('POSTGRES_PASSWORD','')}")

deadline = time.time() + 60
while True:
    try:
        conn = psycopg.connect(dsn, connect_timeout=3)
        conn.close()
        break
    except Exception as e:
        if time.time() > deadline:
            print("postgres not ready:", e, file=sys.stderr)
            sys.exit(1)
        time.sleep(1)

import redis as redislib
r = redislib.Redis.from_url(os.environ.get("REDIS_URL", "redis://redis:6379/0"))
deadline = time.time() + 60
while True:
    try:
        r.ping()
        break
    except Exception as e:
        if time.time() > deadline:
            print("redis not ready:", e, file=sys.stderr)
            sys.exit(1)
        time.sleep(1)
print("dependencies ready")
PY

if [ "${1:-}" = "gunicorn" ] || [ "${1:-}" = "runserver" ] || [ "${1:-}" = "python" ]; then
  # Serialize migrations across containers (django AND control both boot with
  # gunicorn): a Postgres advisory lock is held for the whole migrate run, so
  # two containers racing on first boot cannot migrate simultaneously.
  python - <<'PY' || exit 1
import os

import django
import psycopg

from aether_shared.bootstrap_store import load_bootstrap

load_bootstrap(apply_to_environ=True)
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

host = os.environ.get("POSTGRES_HOST", "postgres")
dsn = (
    f"host={host} port={os.environ.get('POSTGRES_PORT', '5432')} "
    f"dbname={os.environ.get('POSTGRES_DB', 'aether')} "
    f"user={os.environ.get('POSTGRES_USER', 'aether')} "
    f"password={os.environ.get('POSTGRES_PASSWORD', '')}"
) if not host.startswith("/") else (
    f"dbname={os.environ.get('POSTGRES_DB', 'aether')} "
    f"user={os.environ.get('POSTGRES_USER', 'aether')} host={host}"
)

with psycopg.connect(dsn, connect_timeout=10) as conn:
    conn.autocommit = False
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_lock(721834001)")
    try:
        from django.core.management import call_command

        call_command("migrate", interactive=False, verbosity=1)
        conn.commit()
    finally:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(721834001)")
        conn.commit()
print("migrations applied")
PY
  python manage.py collectstatic --noinput >/dev/null 2>&1 || true
  if [ "${SEED_ON_BOOT:-0}" = "1" ]; then
    python manage.py seed_data || true
  fi
  # Aether AI: index platform truth + live DB into AI knowledge (best-effort;
  # the assistant also re-syncs automatically when the index goes stale).
  python manage.py ai_sync_knowledge --quiet || true
fi

exec "$@"
