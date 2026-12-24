"""The /api/v1/dev/* request pipeline.

dev_route(...) wraps every developer-facing resource endpoint with:
  * credential resolution (API keys / OAuth tokens / MCP connector tokens)
  * scope + plan gating (403 with upgrade hints, publishable-key isolation)
  * per-key rate limiting with X-RateLimit-* headers + quota enforcement
  * Idempotency-Key replay for POSTs (feature 9)
  * Aether-Version header handling: deprecation + sunset policy (feature 14)
  * request logging, metering, standard response headers

Views return (data, status) tuples, plain dicts, or HttpResponses. Errors are
raised as DevApiError (or core.api.ApiError from shared services) and are
emitted in the documented error envelope with remediation links.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid as uuidlib
from datetime import timedelta
from functools import wraps

from django.db.models import Q, QuerySet
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.net import client_ip as _client_ip
from aether_shared.utils import utcnow

from core.api import ApiError

from apps.devplatform import enforcement, errors
from apps.devplatform.auth import DevAuthError, resolve_dev_context


class DevApiError(Exception):
    def __init__(self, status: int, code: str, message: str | None = None, details=None):
        self.status = status
        self.code = code
        self.details = details
        self.payload = errors.error_payload(code, message, details)
        super().__init__(code)


def _json(payload, status: int = 200, headers: dict | None = None) -> JsonResponse:
    resp = JsonResponse(payload, status=status, safe=not isinstance(payload, list))
    for k, v in (headers or {}).items():
        resp[k] = str(v)
    return resp


def _parse_body(request) -> dict:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return {}
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError
        return data
    except Exception:
        raise DevApiError(400, "invalid_body") from None


def dev_route(
    methods=("GET",),
    *,
    scope: str | None = None,
    group: str = "api",
    idempotent: bool = False,
    allow_publishable: bool = False,
    staff_org_required: bool = False,
):
    allowed = {m.upper() for m in methods}

    def decorator(view):
        @csrf_exempt
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            started = time.perf_counter()
            request_id = request.headers.get("X-Request-ID") or uuidlib.uuid4().hex
            status_code = 500
            error_code = ""
            ctx = None
            rl = {"allowed": True, "headers": {}, "payload": None}

            # ---- credentials -------------------------------------------------
            try:
                ctx = resolve_dev_context(request)
            except DevAuthError as exc:
                resp = _json(exc.payload, errors.http_for(exc.code))
                resp["X-Request-ID"] = request_id
                _log_request(request, None, request_id, errors.http_for(exc.code), exc.code,
                             round((time.perf_counter() - started) * 1000))
                return resp
            ctx.request_id = request_id

            def _err(status: int, payload: dict, headers: dict | None = None) -> HttpResponse:
                resp = _json(payload, status, headers)
                resp["X-Request-ID"] = request_id
                return resp

            def _finish(resp: HttpResponse, rate_headers: dict | None = None, degraded: bool = False) -> HttpResponse:
                return enforcement.apply_standard_headers(resp, ctx, request, rate_headers, degraded)

            try:
                if request.method not in allowed:
                    raise DevApiError(405, "method_not_allowed")

                if ctx.actor == "publishable" and not allow_publishable:
                    raise DevApiError(401, "key_mode_mismatch")

                # ---- API versioning policy (feature 14) ----------------------
                api_version = request.headers.get("Aether-Version")
                if enforcement.is_sunset(api_version):
                    raise DevApiError(410, "deprecation_sunset",
                                      details={"current_version": enforcement.API_CURRENT_VERSION})
                version_headers = enforcement.version_headers_for(api_version)

                # ---- scope gate ----------------------------------------------
                # A route may serve both reads and writes. Never let its
                # read-scope decorator authorize a mutating HTTP method.
                # Write grants continue to imply read access in scope_allows().
                required_scope = scope
                if scope and scope.startswith("read:") and request.method not in ("GET", "HEAD", "OPTIONS"):
                    required_scope = "write:" + scope.split(":", 1)[1]
                if required_scope and not ctx.scope_allows(required_scope):
                    raise DevApiError(403, "scope_required", details={"scope": required_scope})

                # ---- rate limit (feature 10/11) ------------------------------
                rl = enforcement.check_rate_limit(ctx, request)
                if not rl["allowed"]:
                    resp = _err(429, rl["payload"], rl["headers"])
                    resp["X-Request-ID"] = request_id
                    _log_request(request, ctx, request_id, 429, "rate_limited",
                                 round((time.perf_counter() - started) * 1000))
                    return resp

                # ---- monthly quota (features 69-77) ---------------------------
                quota = enforcement.check_quota(ctx)
                if quota["action"] == "block":
                    resp = _err(429, quota["payload"], rl["headers"])
                    resp["X-Request-ID"] = request_id
                    _log_request(request, ctx, request_id, 429, "quota_exceeded",
                                 round((time.perf_counter() - started) * 1000))
                    return resp

                request.dev_ctx = ctx
                request.json = _parse_body(request)
                request.expand = [e for e in (request.GET.get("expand") or "").split(",") if e]

                # ---- idempotency replay (feature 9) ---------------------------
                if idempotent and request.method == "POST":
                    idem_key = (request.headers.get("Idempotency-Key") or "").strip()[:255]
                    if idem_key:
                        replay = _idempotency_replay(ctx, request, idem_key)
                        if replay is not None:
                            resp = _finish(replay, rl["headers"])
                            resp["X-Request-ID"] = request_id
                            resp["Idempotency-Replayed"] = "true"
                            _meter_and_log(request, ctx, group, resp.status_code,
                                           round((time.perf_counter() - started) * 1000))
                            return resp
                    request.idempotency_key = idem_key or None
                else:
                    request.idempotency_key = None

                # ---- dispatch --------------------------------------------------
                result = view(request, *args, **kwargs)
                if isinstance(result, HttpResponse):
                    resp = _finish(result, rl["headers"], quota.get("degraded", False))
                elif isinstance(result, tuple):
                    data, status = result[0], result[1]
                    extra_headers = result[2] if len(result) > 2 and isinstance(result[2], dict) else {}
                    headers = {**rl["headers"], **version_headers, **(quota.get("headers") or {}), **extra_headers}
                    resp = _finish(_json(data, status, headers), None, quota.get("degraded", False))
                else:
                    headers = {**rl["headers"], **version_headers, **(quota.get("headers") or {})}
                    resp = _finish(_json(result, 200, headers), None, quota.get("degraded", False))
                status_code = resp.status_code

                # ---- idempotency store ------------------------------------------
                if idempotent and request.method == "POST" and getattr(request, "idempotency_key", None) \
                        and resp.status_code < 500 and resp.status_code not in (409,):
                    _idempotency_store(ctx, request, resp)
                return resp

            except DevApiError as exc:
                error_code = exc.code
                resp = _err(exc.status, exc.payload, rl.get("headers"))
                return resp
            except ApiError as exc:
                error_code = exc.code
                resp = _err(exc.status, errors.error_payload(exc.code, exc.message, exc.details), rl.get("headers"))
                return resp
            except Exception as exc:  # noqa: BLE001
                import logging

                logging.getLogger("aether.devapi").exception("unhandled developer api error")
                error_code = "internal_error"
                resp = _err(500, errors.error_payload("internal_error"))
                return resp
            finally:
                if ctx is not None:
                    duration = round((time.perf_counter() - started) * 1000)
                    _meter_and_log(request, ctx, group, status_code, duration, error_code)

        return wrapper
    return decorator


# ---------------------------------------------------------------------------
# idempotency (feature 9)
# ---------------------------------------------------------------------------

def _request_hash(request) -> str:
    return hashlib.sha256(
        f"{request.method}|{request.path}|{request.body.decode('utf-8', 'ignore')}".encode()
    ).hexdigest()


def _idempotency_replay(ctx, request, key: str):
    from apps.devplatform.models import IdempotencyRecord

    rec = IdempotencyRecord.objects.filter(org=ctx.org, key=key).first()
    if not rec:
        return None
    if rec.request_hash != _request_hash(request):
        raise DevApiError(409, "idempotency_conflict")
    if rec.expires_at and rec.expires_at.timestamp() < utcnow().timestamp():
        return None
    return JsonResponse(rec.response_body, status=rec.response_status, safe=not isinstance(rec.response_body, list))


def _idempotency_store(ctx, request, response: JsonResponse) -> None:
    from apps.devplatform.models import IdempotencyRecord

    try:
        body = json.loads(response.content.decode("utf-8"))
        IdempotencyRecord.objects.create(
            org=ctx.org, key=request.idempotency_key, request_hash=_request_hash(request),
            endpoint=request.path, response_status=response.status_code, response_body=body,
            mode=ctx.mode, expires_at=utcnow() + timedelta(hours=24),
        )
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# logging + metering
# ---------------------------------------------------------------------------

def _log_request(request, ctx, request_id: str, status: int, code: str, duration_ms: int) -> None:
    if ctx is None:
        return
    try:
        from apps.devplatform.models import ApiRequestLog

        ApiRequestLog.objects.create(
            org=ctx.org,
            api_key_id=ctx.key_id if ctx.actor == "api_key" else None,
            oauth_app_id=ctx.oauth_app_id if ctx.actor == "oauth" else None,
            connector_id=ctx.connector_id if ctx.actor == "connector" else None,
            request_id=request_id[:40], method=request.method, path=request.path[:300],
            status=status, duration_ms=duration_ms, error_code=(code or "")[:64],
            ip=_client_ip(request) or None,
            user_agent=(request.headers.get("User-Agent", "") or "")[:300],
            mode=ctx.mode,
        )
    except Exception:  # noqa: BLE001 — logging must never break the request path
        pass


def _meter_and_log(request, ctx, group: str, status: int, duration_ms: int, code: str = "") -> None:
    enforcement.meter_call(ctx, group, status, duration_ms)
    _log_request(request, ctx, getattr(ctx, "request_id", ""), status, code, duration_ms)


# ---------------------------------------------------------------------------
# pagination (feature 12) + sparse fieldsets / expand (feature 13)
# ---------------------------------------------------------------------------

def cursor_paginate(request, qs: QuerySet, serializer, *, page_size_default: int = 50, max_page_size: int = 200):
    """Cursor-based pagination on (created_at, id) — stable under inserts.
    Response: {"items": [...], "next_cursor": str|null, "has_more": bool}."""
    try:
        page_size = min(max(1, int(request.GET.get("page_size", page_size_default))), max_page_size)
    except ValueError:
        page_size = page_size_default
    cursor = enforcement.decode_cursor(request.GET.get("cursor"))
    qs = qs.order_by("-created_at", "-id")
    if cursor:
        try:
            from datetime import datetime as _dt

            ts_iso, last_id = cursor.split("|", 1)
            ts = _dt.fromisoformat(ts_iso)
            qs = qs.filter(Q(created_at__lt=ts) | Q(created_at=ts, id__lt=last_id))
        except DevApiError:
            raise
        except Exception:
            raise DevApiError(400, "invalid_field", "Malformed cursor.", details={"field": "cursor"}) from None
    page = list(qs[: page_size + 1])
    has_more = len(page) > page_size
    page = page[:page_size]
    next_cursor = None
    if has_more and page:
        last = page[-1]
        next_cursor = enforcement.encode_cursor(f"{last.created_at.isoformat()}|{last.id}")
    items = [serializer(obj, request=request) for obj in page]
    return {"items": items, "next_cursor": next_cursor, "has_more": has_more}


def apply_fieldsets(item: dict, request) -> dict:
    """Sparse fieldsets: ?fields=a,b,c keeps only those keys (top level)."""
    fields = (request.GET.get("fields") or "").strip()
    if not fields:
        return item
    wanted = {f.strip() for f in fields.split(",") if f.strip()}
    return {k: v for k, v in item.items() if k in wanted}


def wants_expand(request, name: str) -> bool:
    return name in getattr(request, "expand", [])
