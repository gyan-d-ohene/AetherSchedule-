"""Health/readiness probe. Never leaks raw exception strings (they can carry
DSNs, hosts, URLs) — components are reported by name only and details are
logged server-side."""
from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import ping_db

log = logging.getLogger("aether.health")

router = APIRouter()


@router.get("/healthz")
def healthz():
    components = {}
    ok = True

    try:
        components["postgres"] = {"ok": ping_db()}
        if not components["postgres"]["ok"]:
            log.warning("healthz: postgres ping failed")
        ok = ok and components["postgres"]["ok"]
    except Exception as exc:  # noqa: BLE001
        log.warning("healthz: postgres check error: %s", type(exc).__name__)
        components["postgres"] = {"ok": False}
        ok = False

    try:
        import redis as redislib

        r = redislib.Redis.from_url(get_settings().redis_url, socket_connect_timeout=3, socket_timeout=3)
        components["redis"] = {"ok": bool(r.ping())}
        if not components["redis"]["ok"]:
            log.warning("healthz: redis ping failed")
        ok = ok and components["redis"]["ok"]
    except Exception as exc:  # noqa: BLE001
        log.warning("healthz: redis check error: %s", type(exc).__name__)
        components["redis"] = {"ok": False}
        ok = False

    payload = {
        "status": "ok" if ok else "degraded",
        "service": "aether-engine",
        "components": components,
    }
    return JSONResponse(payload, status_code=200 if ok else 503)
