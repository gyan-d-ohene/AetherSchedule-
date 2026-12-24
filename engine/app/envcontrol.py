"""Engine-side kill-switch and runtime-configuration propagation.

The FastAPI engine reads the SAME runtime config store (aether_shared.
runtime_config) via Redis cache + per-request version check. When the master
kill or the `api`/`webhooks`/`workers` surfaces are closed, every request
503s immediately — no restart, no redeploy.

The 503 carries explicit CORS headers (this middleware sits OUTSIDE
CORSMiddleware, so short-circuited responses would otherwise reach browsers
without them and fail the preflight/access check). Allowed origins mirror the
app's CORS configuration.

Also exposes GET /api/v1/sched/config-status (public, booleans only).
"""
from __future__ import annotations

import aether_shared.runtime_config as rc
from fastapi import Request
from fastapi.responses import JSONResponse

# surfaces the engine serves; host_app/public paths are not engine routes
_ENGINE_SURFACE = "api"

# Liveness/readiness probes must stay reachable even during a kill switch or a
# dormant boot — otherwise orchestrators (compose healthchecks, k8s) restart
# the engine forever and the setup wizard can never run.
_ALWAYS_ALLOWED = ("/api/v1/sched/healthz", "/api/v1/sched/config-status", "/healthz")

_CORS_MAX_AGE = "600"


def _allowed_origins() -> list[str]:
    """Same origins CORSMiddleware gets in app.main (site_url + dev URLs).

    4.1: localhost dev origins only when ENGINE_DEBUG=1 (see app.config)."""
    from app.config import get_settings

    origins = [get_settings().site_url]
    if get_settings().engine_debug:
        origins += ["http://localhost:5173", "http://localhost:8080"]
    return origins


def _cors_headers(request: Request) -> dict[str, str]:
    origin = request.headers.get("origin")
    headers: dict[str, str] = {
        "Access-Control-Allow-Methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
        "Access-Control-Allow-Headers": "*",
        "Access-Control-Max-Age": _CORS_MAX_AGE,
    }
    if origin and origin in _allowed_origins():
        headers["Access-Control-Allow-Origin"] = origin
        headers["Access-Control-Allow-Credentials"] = "true"
        headers["Vary"] = "Origin"
    return headers


async def kill_switch_middleware(request: Request, call_next):
    if request.url.path not in _ALWAYS_ALLOWED:
        state = rc.get_system_state()
        if state.get("kill_all") or state.get("master_kill") or not state.get("surfaces", {}).get(_ENGINE_SURFACE, False):
            headers = {"Retry-After": "60", "Cache-Control": "no-store"}
            headers.update(_cors_headers(request))
            return JSONResponse(
                status_code=503,
                content={"error": {"code": "maintenance",
                                   "message": state.get("maintenance_message")
                                   or "Scheduled maintenance. Please try again shortly."}},
                headers=headers,
            )
    response = await call_next(request)
    try:
        response.headers["X-Config-Version"] = str(rc.get_config_version())
    except Exception:  # noqa: BLE001
        pass
    return response


def register(app):
    """Called from engine main.py at startup."""
    app.middleware("http")(kill_switch_middleware)
    rc.start_watcher()  # keep local caches warm via pub/sub

    @app.get("/api/v1/sched/config-status", tags=["health"])
    async def config_status():
        state = rc.get_system_state()
        return {
            "status": "dormant" if state["master_kill"] else ("shutdown" if state["kill_all"] else "active"),
            "config_version": state["config_version"],
            "surfaces": state["surfaces"],
            "engine": "v4.0-stable",
        }
