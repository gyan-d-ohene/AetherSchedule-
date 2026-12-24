"""Health checks for /healthz (Django) — real component probes."""
from __future__ import annotations

import os

from aether_shared.utils import utcnow


def full_health() -> tuple[int, dict]:
    components = {}
    status = 200

    # PostgreSQL
    try:
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        components["postgres"] = {"ok": True}
    except Exception as exc:
        components["postgres"] = {"ok": False, "error": str(exc)[:200]}
        status = 503

    # Redis
    try:
        from core.ratelimit import redis_client

        r = redis_client()
        pong = r.ping()
        info = r.info("server")
        components["redis"] = {"ok": bool(pong), "version": info.get("redis_version")}
    except Exception as exc:
        components["redis"] = {"ok": False, "error": str(exc)[:200]}
        status = 503

    # Celery queue depth (broker reachability proxy)
    try:
        from core.ratelimit import redis_client

        depth = redis_client().llen("celery")
        components["celery_queue"] = {"ok": True, "depth": depth}
    except Exception as exc:
        components["celery_queue"] = {"ok": False, "error": str(exc)[:200]}

    # Migrations consistency
    try:
        from django.db.migrations.executor import MigrationExecutor
        from django.apps import apps as dj_apps

        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        components["migrations"] = {"ok": len(plan) == 0, "unapplied": len(plan)}
        if plan:
            status = 503
    except Exception as exc:
        components["migrations"] = {"ok": False, "error": str(exc)[:200]}

    payload = {
        "status": "ok" if status == 200 else "degraded",
        "time": utcnow().isoformat(),
        "version": os.environ.get("APP_VERSION", "1.0.0"),
        "components": components,
    }
    return status, payload
