"""Request-ID correlation, noindex headers and maintenance-mode gate."""
from __future__ import annotations

import logging
import time
import uuid

from django.http import JsonResponse
from django.urls import Resolver404, resolve

logger = logging.getLogger("aether.request")

# Surfaces that must never be indexed or cached by search engines. Matches both
# the public server (django-admin, SPA host app areas) and the control plane.
NOINDEX_PREFIXES = (
    "/django-admin/",
    "/admin/",
    "/ctl/",
    "/dashboard",
    "/org/",
    "/accounts/",
)


class NoIndexMiddleware:
    """Stamp X-Robots-Tag: noindex on every privileged surface so the staff
    back-office and operator console stay invisible to search engines even if
    a link leaks."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path
        if any(path.startswith(p) or path == p.rstrip("/") for p in NOINDEX_PREFIXES):
            response["X-Robots-Tag"] = "noindex, nofollow, noarchive, nosnippet"
            response["Cache-Control"] = "no-store, no-cache, must-revalidate"
        return response


class RequestIDMiddleware:
    """Attach X-Request-ID to every request and emit one structured log line."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        # sanitize: header is echoed back, so reject oversized/unsafe values
        if len(rid) > 64 or any(c in rid for c in "\r\n\t ") or not all(32 <= ord(c) < 127 for c in rid):
            rid = uuid.uuid4().hex
        request.request_id = rid
        start = time.perf_counter()
        response = self.get_response(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 1)
        response["X-Request-ID"] = rid
        logger.info(
            "%s %s -> %s (%sms)",
            request.method,
            request.path,
            response.status_code,
            duration_ms,
            extra={"request_id": rid},
        )
        return response


class MaintenanceModeMiddleware:
    """Return 503 for non-admin traffic when system_settings.maintenance_mode is on."""

    EXEMPT_PREFIXES = ("/admin/", "/api/v1/auth/login", "/api/v1/auth/me", "/healthz", "/static/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        try:
            from apps.platform.services.settings_service import get_setting

            if get_setting("maintenance_mode", False):
                if request.path.startswith(self.EXEMPT_PREFIXES):
                    pass
                elif self._is_platform_admin(request):
                    pass
                else:
                    return JsonResponse(
                        {"error": {"code": "maintenance", "message": "Site is under maintenance."}},
                        status=503,
                    )
        except Exception:
            pass  # never break the site because the settings read failed
        return self.get_response(request)

    @staticmethod
    def _is_platform_admin(request) -> bool:
        try:
            resolve(request.path)  # raises Resolver404 outside URLConf — defensive
        except Resolver404:
            return False
        from core.auth import resolve_auth

        auth = resolve_auth(request)
        # AuthContext is a dataclass — attribute access, not .get()
        return bool(auth and auth.kind == "user" and auth.is_platform_admin)
