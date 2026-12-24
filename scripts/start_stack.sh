#!/usr/bin/env bash
# Local (non-Docker) development stack starter.
# Requires PostgreSQL 16 + Redis 7 reachable via the bootstrap store.
#   public Django :8000 (incl. the administrator panel)   engine :8001   SPA :5173
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="$(pwd)"
LOGDIR="${LOGDIR:-/tmp/aether-logs}"
mkdir -p "$LOGDIR"

echo "== stopping existing servers =="
pkill -f "manage.py runserver" 2>/dev/null || true
pkill -f "uvicorn app.main" 2>/dev/null || true
sleep 2

export PYTHONPATH="$BASE/shared:$BASE/backend"

echo "== starting django :8000 (API + administrator panel) =="
( cd "$BASE/backend" && DJANGO_SETTINGS_MODULE=config.settings \
    nohup python manage.py runserver 0.0.0.0:8000 > "$LOGDIR/django.log" 2>&1 & )

echo "== starting engine :8001 =="
( cd "$BASE/engine" && \
    nohup python -m uvicorn app.main:app --host 0.0.0.0 --port 8001 > "$LOGDIR/engine.log" 2>&1 & )

echo "== starting SPA :5173 =="
( cd "$BASE/frontend" && nohup npm run dev -- --port 5173 --host > "$LOGDIR/frontend.log" 2>&1 & )

sleep 8
echo "== health =="
curl -s -o /dev/null -w "api    :8000 → %{http_code}\n" http://localhost:8000/healthz
curl -s -o /dev/null -w "admin  :8000 → %{http_code}\n" http://localhost:8000/django-admin/login/
curl -s -o /dev/null -w "engine :8001 → %{http_code}\n" http://localhost:8001/api/v1/sched/healthz
curl -s -o /dev/null -w "spa    :5173 → %{http_code}\n" http://localhost:5173/
echo "logs in $LOGDIR"
