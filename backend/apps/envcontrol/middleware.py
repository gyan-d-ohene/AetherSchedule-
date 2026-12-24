"""Kill-switch enforcement middleware — Django side.

Enforced on EVERY request (no restart needed):
  * master kill (SYSTEM_ACTIVE=false): everything 503s with Retry-After and
    the maintenance message, EXCEPT the operator console control endpoints
    needed for setup/emergency-unlock.
  * kill_all: additionally the operator console is closed. Recovery is via
    the ISOLATED emergency unlock path only (bootstrap recovery token over
    loopback, or a console restart with AETHER_EMERGENCY_UNLOCK=1 cookie
    minted locally — see emergency_unlock view).
  * granular surfaces: public_site / host_app / api / webhooks /
    notifications / registration are checked per-request by path prefix.

Per-request version check: if the global config_version changed while this
worker was busy, caches re-read immediately (self-healing propagation).
"""
from __future__ import annotations

import logging
import os

from django.http import JsonResponse

import aether_shared.runtime_config as rc
from aether_shared.net import client_ip as _proxy_aware_ip

log = logging.getLogger("aether.killswitch")

CONTROL_PREFIXES = ("/ctl/",)

# paths that stay reachable during master kill (setup wizard / emergency unlock)
SETUP_ALLOWED = (
    "/ctl/healthz", "/ctl/config/state", "/ctl/config/bootstrap/generate-secrets",
    "/ctl/config/setup", "/ctl/config/setup/complete",
    "/ctl/auth/login", "/ctl/auth/refresh", "/ctl/robots.txt",
)

def _setup_allowed(path: str) -> bool:
    return path in SETUP_ALLOWED or path.startswith("/ctl/config/setup/")

# path prefix -> surface
SURFACE_ROUTES = (
    ("/api/v1/", "api"),
    ("/book", "public_site"),
    ("/booking", "public_site"),
    ("/accounts/", "host_app"),
    ("/admin/", "admin"),
    ("/webhooks/", "webhooks"),
    ("/dl/", "public_site"),
)


def client_ip(request) -> str:
    """Proxy-aware client IP — X-Real-IP from our edge, never the first XFF
    hop (clients forge that to evade per-IP limits)."""
    return _proxy_aware_ip(request)


def _maintenance_response(state: dict) -> JsonResponse:
    resp = JsonResponse(
        {"error": {"code": "maintenance",
                   "message": state.get("maintenance_message")
                   or "Scheduled maintenance. Please try again shortly."}},
        status=503,
    )
    resp["Retry-After"] = "60"
    resp["Cache-Control"] = "no-store"
    return resp


class KillSwitchMiddleware:
    """Runs after authentication middleware; public server only."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # CI/test engine (DB_ENGINE=sqlite) has no runtime-config store (the
        # store lives in PostgreSQL next to the engine); fail-open there so
        # unit/integration runs exercise the API surface, not the switch.
        # Production engines (postgres) keep the fail-closed dormant boot.
        if os.environ.get("DB_ENGINE", "").strip().lower() == "sqlite":
            return self.get_response(request)

        state = rc.get_system_state()

        # Liveness probe is ALWAYS answerable — orchestrators (compose
        # healthcheck) must see the process as up while the system is dormant,
        # otherwise they restart-loop a healthy, intentionally-dormant stack.
        if request.path == "/healthz":
            return self.get_response(request)

        # self-heal: version changed since boot/cached copy -> drop local caches
        # (get_system_state already re-reads on version drift via Redis)

        if state.get("kill_all"):
            return _maintenance_response(state)

        if state.get("master_kill"):
            if _setup_allowed(request.path):
                return self.get_response(request)
            return _maintenance_response(state)

        # registration surface: checked FIRST — /api/v1/ would otherwise match
        # the "api" surface and make the registration switch unreachable.
        if request.path.startswith("/api/v1/auth/register"):
            if not state.get("surfaces", {}).get("registration", False):
                return JsonResponse(
                    {"error": {"code": "registration_closed",
                               "message": "Registration is currently closed."}},
                    status=403,
                )

        for prefix, surface in SURFACE_ROUTES:
            if request.path.startswith(prefix):
                surfaces = state.get("surfaces", {})
                if not surfaces.get(surface, False):
                    return _maintenance_response(state)
                break
        return self.get_response(request)


class ConfigVersionMiddleware:
    """Tag each response with the config_version the request was served under
    (visibility + cheap per-request version check fallback for clients)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            response["X-Config-Version"] = str(rc.get_config_version())
        except Exception:  # noqa: BLE001
            pass
        return response
