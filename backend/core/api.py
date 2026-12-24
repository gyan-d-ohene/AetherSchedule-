"""Minimal, explicit REST framework for Django views.

Envelope conventions:
  success  -> JSON body (single object or list) or {"items": [...], "total": n, "page": p, "page_size": s}
  error    -> {"error": {"code": str, "message": str, "details": any}} with proper HTTP status

api_route(...) handles: method dispatch, JSON body parsing, JWT/API-key auth,
org-context + RBAC permission checks, rate limiting, and error mapping.
Views stay thin; business logic lives in services modules.
"""
from __future__ import annotations

import json
from functools import wraps

from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.net import client_ip

from core.auth import AuthContext, resolve_auth
from core.permissions import has_permission


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details


def error_response(status: int, code: str, message: str, details=None) -> JsonResponse:
    return JsonResponse(
        {"error": {"code": code, "message": message, **({"details": details} if details is not None else {})}},
        status=status,
    )


def _client_ip(request):
    """Proxy-aware client IP (X-Real-IP from our edge; never the first XFF hop
    which clients can forge) — see aether_shared.net."""
    return client_ip(request)


def _parse_json(request) -> dict:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return {}
    body = request.body or b""
    stripped = body.strip()
    # empty payload, or a contentless multipart envelope (some clients POST
    # a bare boundary when there is no data) — treat as an empty JSON object
    if not stripped or (stripped.startswith(b"--") and b"\r\n\r\n" not in stripped):
        return {}
    try:
        data = json.loads(body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except Exception:
        raise ApiError(400, "invalid_body", "Request body must be a JSON object.")


def api_route(
    methods=("GET",),
    *,
    auth: str = "public",          # "public" | "user" | "any"(user or api key) | "guest"
    perm: str | None = None,       # RBAC permission; requires org context (org_slug / org_id kwarg)
    staff: bool = False,           # platform admin only
    rate: str | None = None,       # "limit/window" per IP
):
    methods = {m.upper() for m in methods}

    def decorator(view):
        @csrf_exempt
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            try:
                return _dispatch(request, view, args, kwargs, methods, auth, perm, staff, rate)
            except ApiError as exc:
                return error_response(exc.status, exc.code, exc.message, exc.details)
            except Exception as exc:  # noqa: BLE001
                import logging

                from django.conf import settings as dj_settings

                logging.getLogger("aether.api").exception("unhandled api error")
                return error_response(
                    500,
                    "internal_error",
                    "Internal server error" if not dj_settings.DEBUG else f"Internal server error: {exc}",
                )

        return wrapper

    return decorator


def _dispatch(request, view, args, kwargs, methods, auth, perm, staff, rate):
    if request.method not in methods:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")

    if rate:
        from core.ratelimit import rate_limit

        allowed, _, retry = rate_limit(f"{request.path}:{_client_ip(request)}", rate)
        if not allowed:
            resp = error_response(429, "rate_limited", "Too many requests. Please retry later.")
            resp["Retry-After"] = str(retry)
            return resp

    request.json = _parse_json(request)
    request.auth: AuthContext | None = None

    if auth in ("user", "any", "guest"):
        ctx = resolve_auth(request)
        if auth == "guest":
            if ctx is not None:
                request.auth = ctx
        else:
            if ctx is None:
                return error_response(401, "unauthorized", "Authentication required.")
            if staff and not ctx.is_platform_admin:
                return error_response(403, "forbidden", "Platform admin required.")
            if auth == "user" and ctx.kind == "api_key":
                return error_response(403, "forbidden", "This endpoint requires a user session.")
            request.auth = ctx

    if staff and auth != "guest":
        if request.auth is None or not request.auth.is_platform_admin:
            return error_response(403, "forbidden", "Platform admin required.")

    request.org = None
    if perm is not None:
        org = _resolve_org(request, kwargs)
        if org is None:
            return error_response(404, "not_found", "Organization not found.")
        request.org = org
        if not _check_org_permission(request, org, perm):
            return error_response(403, "forbidden", f"Missing permission: {perm}")

    result = view(request, *args, **kwargs)
    if isinstance(result, (HttpResponse, JsonResponse, StreamingHttpResponse)):
        # StreamingHttpResponse covers FileResponse (report/avatar/ICS downloads)
        return result
    if isinstance(result, tuple):
        data, status = result
        return JsonResponse(data, status=status, safe=not isinstance(data, list))
    return JsonResponse(result)


def _resolve_org(request, kwargs):
    from apps.orgs.models import Organization

    slug = kwargs.get("org_slug") or request.json.get("org_slug") or request.GET.get("org_slug")
    if slug:
        return Organization.objects.filter(slug=slug, status__in=("active", "suspended")).first()
    org_id = kwargs.get("org_id") or request.json.get("org_id")
    if org_id:
        return Organization.objects.filter(
            id=org_id, status__in=("active", "suspended")
        ).first()
    if request.auth and request.auth.kind == "api_key":
        return request.auth.org and Organization.objects.filter(id=request.auth.org_id).first()
    return None


def _check_org_permission(request, org, perm: str) -> bool:
    from apps.orgs.models import Membership

    if request.auth and request.auth.kind == "api_key":
        return request.auth.org_id == str(org.id) and _scope_allows(request.auth, perm)
    if not request.auth or request.auth.kind != "user":
        return False
    # platform admins act with full org permissions (audited at the view layer)
    if request.auth.is_platform_admin:
        return True
    membership = Membership.objects.filter(org_id=org.id, user_id=request.auth.user_id, status="active").first()
    if not membership:
        return False
    return has_permission(membership.role, str(org.id), perm)


def _scope_allows(auth: AuthContext, perm: str) -> bool:
    if "*" in auth.scopes or "platform.*" in auth.scopes:
        return True
    return perm in auth.scopes


def get_org_id(request) -> str | None:
    return str(request.org.id) if getattr(request, "org", None) else None


def paginate_params(request, default_page_size: int = 25, max_page_size: int = 100):
    try:
        page = max(1, int(request.GET.get("page", 1)))
    except ValueError:
        page = 1
    try:
        page_size = min(max_page_size, max(1, int(request.GET.get("page_size", default_page_size))))
    except ValueError:
        page_size = default_page_size
    return page, page_size


def paginate(request, queryset, serializer, *, default_page_size: int = 25):
    """Server-side pagination. Returns the standard list envelope."""
    from django.core.paginator import Paginator

    page, page_size = paginate_params(request, default_page_size)
    paginator = Paginator(queryset, page_size)
    items = paginator.get_page(page)
    return {
        "items": [serializer(o) for o in items.object_list],
        "total": paginator.count,
        "page": page,
        "page_size": page_size,
        "pages": paginator.num_pages,
    }
