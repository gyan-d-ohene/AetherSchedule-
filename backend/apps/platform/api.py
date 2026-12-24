"""platform.api — user-level endpoints (notifications, API keys, webhooks,
feature flags, reports, analytics) and the platform-admin surface.

Platform admin rules:
  * every action is audited (actor = request.auth.user_id, request passed);
  * impersonation tokens (typ="impersonate") can never call admin endpoints
    (403 "impersonation cannot impersonate") — nested impersonation is blocked;
  * secrets (API key raw key, webhook signing secret) are returned exactly once
    at creation and never persisted in plaintext.
"""
from __future__ import annotations

import functools

from django.views.decorators.csrf import csrf_exempt
import secrets
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.http import FileResponse, HttpResponse, JsonResponse
from django.utils import timezone

from aether_shared.constants import PERMISSIONS
from aether_shared.enums import REPORT_FORMATS, REPORT_TYPES, WEBHOOK_EVENTS
from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError, api_route, paginate
from core.audit import audit

from django.template.defaultfilters import slugify

from apps.platform.services.settings_service import get_setting

# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def _no_content() -> HttpResponse:
    return HttpResponse(status=204)


def _actor(request):
    from apps.accounts.models import User

    return User.objects.filter(id=request.auth.user_id).first()


def _fernet():
    """Fernet instance or None when FERNET_KEY is not configured."""
    if not getattr(settings, "FERNET_KEY", None):
        return None
    from cryptography.fernet import Fernet

    return Fernet(settings.FERNET_KEY.encode())


def _fernet_encrypt(value: str) -> bytes | None:
    f = _fernet()
    if f is None:
        return None
    return f.encrypt(value.encode())


def _auth_ctx(request):
    """resolve_auth with request caching — safe to call before core.api's
    _dispatch has run (request.auth is only assigned there)."""
    from core.auth import resolve_auth

    if getattr(request, "auth", None) is not None:
        return request.auth
    ctx = resolve_auth(request)
    if ctx is not None:
        request.auth = ctx  # cached; core.api re-resolves harmlessly
    return ctx


def staff_route(methods=("GET",), *, rate: str | None = None, scope: str | None = None):
    """Decorator for platform-admin endpoints: staff=True plus an explicit
    block for impersonation tokens (admin endpoints must never run nested).

    ``scope`` enforces the console role model (apps.control.permissions):
    operator_role must grant the scope or the call 403s. These views are only
    mounted on the control host, so the bearer is always a console token."""

    def deco(view):
        protected = api_route(methods=methods, auth="user", staff=True, rate=rate)(view)

        @csrf_exempt  # Bearer-token auth only — no ambient cookie credentials
        @functools.wraps(view)
        def wrapper(request, *args, **kwargs):
            ctx = _auth_ctx(request)
            if ctx is not None and ctx.typ == "impersonate":
                return _error(403, "impersonation_forbidden", "Impersonation cannot impersonate.")
            if scope:
                from apps.control.permissions import require_scope

                try:
                    require_scope(request, scope)
                except ApiError as exc:
                    return _error(exc.status, exc.code, exc.message, exc.details)
            return protected(request, *args, **kwargs)

        return wrapper

    return deco


def platform_org_route(methods=("GET",), *, perm: str, rate: str | None = None):
    """api_route wrapper for org-scoped endpoints whose org comes from a
    ``org_slug`` URL kwarg, ``?org_slug=`` or body ``org_slug``: passes ``perm``
    through to core.api (so request.org resolves) but 404s first for
    non-members — the org isolation pattern from apps.orgs.api (no
    org enumeration)."""

    def deco(view):
        protected = api_route(methods=methods, auth="user", perm=perm, rate=rate)(view)

        @functools.wraps(protected)
        def wrapper(request, *args, **kwargs):
            try:
                _anti_enumeration(request, kwargs)
            except ApiError as exc:
                return _error(exc.status, exc.code, exc.message, exc.details)
            return protected(request, *args, **kwargs)

        return wrapper

    return deco


def _anti_enumeration(request, kwargs=None) -> None:
    """404 when the caller has no active membership in the target org.
    Platform admins and correctly-scoped API keys pass through."""
    from apps.orgs.models import Membership, Organization

    slug = (kwargs or {}).get("org_slug") or request.GET.get("org_slug")
    if not slug and request.method not in ("GET", "HEAD", "OPTIONS"):
        if not hasattr(request, "json"):  # body not parsed yet — do it now
            from core.api import _parse_json

            try:
                request.json = _parse_json(request)
            except ApiError:
                request.json = {}
        slug = request.json.get("org_slug")
    if not slug:
        return  # no org context requested — core.api will 404 via _resolve_org
    org = Organization.objects.filter(slug=slug, status__in=("active", "suspended")).first()
    if org is None:
        raise ApiError(404, "not_found", "Organization not found.")
    ctx = _auth_ctx(request)
    if ctx is None:
        return  # unauthenticated -> core.api returns 401
    if ctx.kind == "api_key":
        if ctx.org_id != str(org.id):
            raise ApiError(404, "not_found", "Organization not found.")
        return
    if ctx.is_platform_admin:
        return
    if not Membership.objects.filter(org_id=org.id, user_id=ctx.user_id, status="active").exists():
        raise ApiError(404, "not_found", "Organization not found.")


def _check_object_permission(request, org, perm: str) -> None:
    """core.api-equivalent permission check for routes whose org is derived
    from an object row (id-only paths, no org_slug available)."""
    from apps.orgs.models import Membership
    from core.permissions import has_permission

    ctx = request.auth
    if ctx.kind == "api_key":
        if ctx.org_id != str(org.id) or not ("*" in ctx.scopes or "platform.*" in ctx.scopes or perm in ctx.scopes):
            raise ApiError(404, "not_found", "Not found.")
        return
    if ctx.is_platform_admin:
        return
    m = Membership.objects.filter(org_id=org.id, user_id=ctx.user_id, status="active").first()
    if not m:
        raise ApiError(404, "not_found", "Not found.")
    if not has_permission(m.role, str(org.id), perm):
        raise ApiError(403, "forbidden", f"Missing permission: {perm}")


def _error(status: int, code: str, message: str, details=None) -> JsonResponse:
    from core.api import error_response

    return error_response(status, code, message, details)


def _parse_date(value: str | None):
    if not value:
        return None
    from datetime import datetime, time

    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(400, "invalid_date", "Dates must be ISO 8601.") from None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt)
    # Date-only `to` values mean "end of that day" so the last day is included.
    if len(value) == 10 and dt.time() == time(0, 0):
        from datetime import timedelta

        dt = dt + timedelta(days=1) - timedelta(microseconds=1)
    return dt


def _user_dict(u, extra: dict | None = None) -> dict:
    data = {
        "id": str(u.id),
        "email": u.email,
        "full_name": u.full_name,
        "display_name": u.display_name,
        "avatar": u.avatar,
        "timezone": u.timezone,
        "language": u.language,
        "email_verified": u.email_verified,
        "is_2fa_enabled": u.is_2fa_enabled,
        "is_platform_admin": u.is_platform_admin,
        "is_active": u.is_active,
        "is_suspended": u.is_suspended,
        "suspended_at": u.suspended_at.isoformat() if u.suspended_at else None,
        "suspension_reason": u.suspension_reason,
        "locked_until": u.locked_until.isoformat() if u.locked_until else None,
        "failed_login_count": u.failed_login_count,
        "public_slug": u.public_slug,
        "created_at": u.created_at.isoformat(),
    }
    if extra:
        data.update(extra)
    return data


# --------------------------------------------------------------------------------------
# notifications (user)
# --------------------------------------------------------------------------------------


def notification_dict(n) -> dict:
    return {
        "id": str(n.id),
        "type": n.type,
        "title": n.title,
        "body": n.body,
        "payload": n.payload,
        "read_at": n.read_at.isoformat() if n.read_at else None,
        "created_at": n.created_at.isoformat(),
    }


@api_route(methods=("GET",), auth="user")
def notifications_list(request):
    from django.db.models import F

    from apps.platform.models import Notification

    # unread first (NULLs first), then newest
    qs = (
        Notification.objects.filter(user_id=request.auth.user_id)
        .order_by(F("read_at").asc(nulls_first=True), "-created_at")
    )
    return paginate(request, qs, notification_dict, default_page_size=50)


@api_route(methods=("POST",), auth="user")
def notification_read(request, notification_id):
    from apps.platform.models import Notification

    n = Notification.objects.filter(id=notification_id, user_id=request.auth.user_id).first()
    if not n:
        raise ApiError(404, "notification_not_found", "Notification not found.")
    if not n.read_at:
        n.read_at = utcnow()
        n.save(update_fields=["read_at"])
    return notification_dict(n)


@api_route(methods=("POST",), auth="user")
def notifications_read_all(request):
    from apps.platform.models import Notification

    updated = Notification.objects.filter(user_id=request.auth.user_id, read_at__isnull=True).update(read_at=utcnow())
    return {"updated": updated}


# --------------------------------------------------------------------------------------
# API keys (org perm api_keys.manage)
# --------------------------------------------------------------------------------------


def api_key_dict(k, raw: str | None = None) -> dict:
    data = {
        "id": str(k.id),
        "name": k.name,
        "org_id": str(k.org_id),
        "prefix": k.key_prefix,
        "scopes": list(k.scopes or []),
        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
        "expires_at": k.expires_at.isoformat() if k.expires_at else None,
        "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None,
        "created_at": k.created_at.isoformat(),
    }
    if raw is not None:  # shown exactly once, at creation
        data["key"] = raw
    return data


def _validate_scopes(scopes) -> list[str]:
    if not isinstance(scopes, list) or not scopes:
        raise ApiError(400, "invalid_scopes", "Field 'scopes' must be a non-empty list.")
    invalid = [s for s in scopes if not isinstance(s, str) or (s != "*" and s not in PERMISSIONS)]
    if invalid:
        raise ApiError(400, "invalid_scopes", f"Unknown scopes: {', '.join(str(s) for s in invalid)}")
    return list(dict.fromkeys(scopes))


@platform_org_route(methods=("GET", "POST"), perm="api_keys.manage")
def api_keys_collection(request, org_slug=None):
    from apps.platform.models import ApiKey

    if request.method == "GET":
        qs = ApiKey.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, api_key_dict)
    return _api_key_create(request)


def _api_key_create(request):
    from apps.platform.models import ApiKey

    from core.entitlements import enforce_feature

    enforce_feature(request.org, "api_access", "API access")
    name = (request.json.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    scopes = _validate_scopes(request.json.get("scopes"))

    # the stored prefix is the part of the raw key before the first dot —
    # exactly what core.auth._resolve_api_key / engine deps.resolve_api_key
    # look up from the X-API-Key header ("aeth_<hex>.<secret>").
    prefix = f"aeth_{secrets.token_hex(4)}"
    secret = secrets.token_urlsafe(24)
    raw = f"{prefix}.{secret}"                  # full key — shown ONCE
    expires_at = None
    if request.json.get("expires_at"):
        expires_at = _parse_date(request.json["expires_at"])

    key = ApiKey.objects.create(
        org=request.org,
        name=name,
        key_prefix=prefix,
        key_hash=hash_token(raw),
        secret_enc=_fernet_encrypt(raw),       # None when FERNET_KEY missing → hash-only
        scopes=scopes,
        created_by=_actor(request),
        expires_at=expires_at,
    )
    audit("api_key.created", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="api_key", target_id=str(key.id), metadata={"name": name, "prefix": prefix},
          request=request)
    return api_key_dict(key, raw=raw), 201


@api_route(methods=("DELETE",), auth="user")
def api_keys_revoke(request, key_id):
    """Revoke by id — the org is taken from the key row, then permission-checked."""
    from apps.platform.models import ApiKey

    key = ApiKey.objects.select_related("org").filter(id=key_id).first()
    if not key:
        raise ApiError(404, "not_found", "API key not found.")
    _check_object_permission(request, key.org, "api_keys.manage")
    if not key.revoked_at:
        key.revoked_at = utcnow()
        key.save(update_fields=["revoked_at"])
    audit("api_key.revoked", actor_id=request.auth.user_id, org_id=str(key.org_id),
          target_type="api_key", target_id=str(key.id), metadata={"prefix": key.key_prefix},
          request=request)
    return _no_content()


# --------------------------------------------------------------------------------------
# webhooks (org perm webhooks.manage)
# --------------------------------------------------------------------------------------


def webhook_dict(w) -> dict:
    return {
        "id": str(w.id),
        "url": w.url,
        "events": list(w.events or []),
        "is_active": w.is_active,
        "created_at": w.created_at.isoformat(),
        # NOTE: secret_hash/secret_enc never leave the API.
    }


@platform_org_route(methods=("GET", "POST"), perm="webhooks.manage")
def webhooks_collection(request, org_slug=None):
    from apps.platform.models import Webhook

    if request.method == "GET":
        qs = Webhook.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, webhook_dict)
    return _webhook_create(request)


def _webhook_create(request):
    from apps.platform.models import Webhook

    from core.entitlements import enforce_feature

    enforce_feature(request.org, "webhooks", "Webhooks")
    url = (request.json.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ApiError(400, "invalid_url", "Field 'url' must be an http(s) URL.")
    # 4.1: SSRF guard — reject private/loopback/link-local/metadata targets at
    # create time (same validator the v2 devplatform webhooks use).
    from apps.devplatform.api_resources import validate_outbound_url

    try:
        url = validate_outbound_url(url)
    except ValueError as exc:
        raise ApiError(400, "invalid_url", str(exc)) from exc
    events = request.json.get("events")
    if not isinstance(events, list) or not events:
        raise ApiError(400, "invalid_events", "Field 'events' must be a non-empty list.")
    invalid = [e for e in events if e not in WEBHOOK_EVENTS]
    if invalid:
        raise ApiError(400, "invalid_events", f"Unknown events: {', '.join(map(str, invalid))}")

    secret = secrets.token_urlsafe(32)
    hook = Webhook.objects.create(
        org=request.org,
        url=url,
        secret_enc=_fernet_encrypt(secret),   # None when FERNET_KEY missing → hash-only
        secret_hash=sha256_hex(secret),
        events=list(dict.fromkeys(events)),
        created_by=_actor(request),
    )
    audit("webhook.created", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="webhook", target_id=str(hook.id), metadata={"url": url}, request=request)
    return {"webhook": webhook_dict(hook), "secret": secret}, 201  # raw secret shown ONCE


def _get_webhook_checked(request, webhook_id):
    """Fetch a webhook by id and permission-check against its owning org."""
    from apps.platform.models import Webhook

    hook = Webhook.objects.select_related("org").filter(id=webhook_id).first()
    if not hook:
        raise ApiError(404, "webhook_not_found", "Webhook not found.")
    _check_object_permission(request, hook.org, "webhooks.manage")
    return hook


@api_route(methods=("PATCH", "DELETE"), auth="user")
def webhook_detail(request, webhook_id):
    """Method dispatcher: PATCH -> update, DELETE -> revoke+delete."""
    handler = {"PATCH": _webhook_update, "DELETE": _webhook_delete}.get(request.method)
    if not handler:
        return _error(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, webhook_id)


def _webhook_update(request, webhook_id):
    hook = _get_webhook_checked(request, webhook_id)
    changed = []
    if "url" in request.json:
        url = (request.json["url"] or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ApiError(400, "invalid_url", "Field 'url' must be an http(s) URL.")
        # 4.1: SSRF guard on update as well — a URL swapped in later must pass
        # the same private-network check as at creation.
        from apps.devplatform.api_resources import validate_outbound_url

        try:
            url = validate_outbound_url(url)
        except ValueError as exc:
            raise ApiError(400, "invalid_url", str(exc)) from exc
        hook.url = url
        changed.append("url")
    if "events" in request.json:
        events = request.json["events"]
        if not isinstance(events, list) or not events or any(e not in WEBHOOK_EVENTS for e in events):
            raise ApiError(400, "invalid_events", "Field 'events' must be a non-empty list of known events.")
        hook.events = list(dict.fromkeys(events))
        changed.append("events")
    if "is_active" in request.json:
        if not isinstance(request.json["is_active"], bool):
            raise ApiError(400, "invalid_field", "Field 'is_active' must be a boolean.")
        hook.is_active = request.json["is_active"]
        changed.append("is_active")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    hook.save()
    audit("webhook.updated", actor_id=request.auth.user_id, org_id=str(hook.org_id),
          target_type="webhook", target_id=str(hook.id), metadata={"fields": changed}, request=request)
    return webhook_dict(hook)


def _webhook_delete(request, webhook_id):
    hook = _get_webhook_checked(request, webhook_id)
    audit("webhook.deleted", actor_id=request.auth.user_id, org_id=str(hook.org_id),
          target_type="webhook", target_id=str(hook.id), metadata={"url": hook.url}, request=request)
    hook.delete()
    return _no_content()


def delivery_dict(d) -> dict:
    return {
        "id": str(d.id),
        "event_type": d.event_type,
        "response_status": d.response_status,
        "attempts": d.attempts,
        "next_retry_at": d.next_retry_at.isoformat() if d.next_retry_at else None,
        "delivered_at": d.delivered_at.isoformat() if d.delivered_at else None,
        "created_at": d.created_at.isoformat(),
    }


@api_route(methods=("GET",), auth="user")
def webhook_deliveries(request, webhook_id):
    from apps.platform.models import WebhookDelivery

    hook = _get_webhook_checked(request, webhook_id)
    qs = WebhookDelivery.objects.filter(webhook=hook).order_by("-created_at")
    return paginate(request, qs, delivery_dict)


@api_route(methods=("POST",), auth="user")
def webhook_test(request, webhook_id):
    from apps.platform.models import WebhookDelivery

    hook = _get_webhook_checked(request, webhook_id)
    if not hook.is_active:
        raise ApiError(409, "webhook_inactive", "Enable the webhook before sending a test event.")
    delivery = WebhookDelivery.objects.create(
        webhook=hook, event_type="booking.created", payload={"test": True}
    )
    try:
        from apps.platform.tasks import deliver_webhook

        # eager celery executes inline; failures (e.g. unreachable target) are
        # already recorded on the delivery row — swallow the propagated error.
        deliver_webhook.delay(str(delivery.id))
    except Exception:  # noqa: BLE001
        pass
    delivery.refresh_from_db()
    return {"delivery": delivery_dict(delivery), "queued": True}


# --------------------------------------------------------------------------------------
# feature flags (user member of org)
# --------------------------------------------------------------------------------------


def _effective_flags(org_id: str | None, user_id: str) -> list[dict]:
    from apps.platform.models import FeatureFlag

    out = []
    for flag in FeatureFlag.objects.all().order_by("key"):
        enabled = bool(flag.is_enabled_globally)
        if not enabled and org_id and str(org_id) in (flag.enabled_org_ids or []):
            enabled = True
        if not enabled and user_id and str(user_id) in (flag.enabled_user_ids or []):
            enabled = True
        out.append({"key": flag.key, "description": flag.description, "enabled": enabled})
    return out


@api_route(methods=("GET",), auth="user")
def feature_flags_effective(request):
    """Effective flags for the caller's org (?org_slug=, membership-checked)."""
    from apps.orgs.models import Membership, Organization

    org_slug = request.GET.get("org_slug")
    org_id = None
    if org_slug:
        org = Organization.objects.filter(slug=org_slug, status__in=("active", "suspended")).first()
        if not org or not Membership.objects.filter(
            org_id=org.id, user_id=request.auth.user_id, status="active"
        ).exists():
            # 404 (not 403) — never leak org existence
            raise ApiError(404, "not_found", "Organization not found.")
        org_id = str(org.id)
    items = _effective_flags(org_id, request.auth.user_id)
    return {"items": items, "total": len(items)}


# --------------------------------------------------------------------------------------
# reports (perm reports.manage via org context)
# --------------------------------------------------------------------------------------


def scheduled_report_dict(r) -> dict:
    return {
        "id": str(r.id),
        "org_id": str(r.org_id),
        "report_type": r.report_type,
        "format": r.format,
        "filters": r.filters,
        "schedule_cron": r.schedule_cron,
        "last_run_at": r.last_run_at.isoformat() if r.last_run_at else None,
        "next_run_at": r.next_run_at.isoformat() if r.next_run_at else None,
        "created_at": r.created_at.isoformat(),
    }


def generated_report_dict(r) -> dict:
    return {
        "id": str(r.id),
        "org_id": str(r.org_id) if r.org_id else None,
        "user_id": str(r.user_id) if r.user_id else None,
        "report_type": r.report_type,
        "format": r.format,
        "filters": r.filters,
        "row_count": r.row_count,
        "created_at": r.created_at.isoformat(),
    }


def _get_scheduled(request, report_id):
    """Fetch a scheduled report by id and permission-check against its org."""
    from apps.platform.models import ScheduledReport

    sched = ScheduledReport.objects.select_related("org").filter(id=report_id).first()
    if not sched:
        raise ApiError(404, "report_not_found", "Scheduled report not found.")
    _check_object_permission(request, sched.org, "reports.manage")
    return sched


@platform_org_route(methods=("GET", "POST"), perm="reports.manage")
def reports_scheduled(request, org_slug=None):
    from apps.platform.models import ScheduledReport
    from apps.platform.services.reports import generate_report

    if request.method == "GET":
        qs = ScheduledReport.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, scheduled_report_dict)

    report_type = request.json.get("report_type")
    if report_type not in REPORT_TYPES:
        raise ApiError(400, "invalid_report_type", f"report_type must be one of: {', '.join(REPORT_TYPES)}")
    fmt = request.json.get("format", "csv")
    if fmt not in REPORT_FORMATS:
        raise ApiError(400, "invalid_format", "format must be csv or json.")
    filters = request.json.get("filters")
    if filters is not None and not isinstance(filters, dict):
        raise ApiError(400, "invalid_filters", "filters must be an object.")
    # validate one-shot schedules produce a real report for the current org
    try:
        generate_report(report_type=report_type, org=request.org, user=_actor(request),
                        fmt=fmt, filters=filters or {})
    except ValueError as exc:
        raise ApiError(400, "invalid_report", str(exc)) from exc
    sched = ScheduledReport.objects.create(
        org=request.org,
        user=_actor(request),
        report_type=report_type,
        format=fmt,
        filters=filters or {},
        schedule_cron=request.json.get("schedule_cron") or "",
    )
    return scheduled_report_dict(sched), 201


@api_route(methods=("PATCH", "DELETE"), auth="user")
def reports_scheduled_detail(request, report_id):
    from apps.platform.models import ScheduledReport

    sched = _get_scheduled(request, report_id)
    if request.method == "DELETE":
        sched.delete()
        return _no_content()
    changed = []
    if "schedule_cron" in request.json:
        sched.schedule_cron = str(request.json["schedule_cron"] or "")
        changed.append("schedule_cron")
    if "filters" in request.json:
        if not isinstance(request.json["filters"], dict):
            raise ApiError(400, "invalid_filters", "filters must be an object.")
        sched.filters = request.json["filters"]
        changed.append("filters")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    sched.save()
    return scheduled_report_dict(sched)


@platform_org_route(methods=("POST",), perm="reports.manage")
def reports_generate(request, org_slug=None):
    """One-shot generation into REPORTS_DIR + download-center row."""
    from apps.platform.services.reports import generate_report

    report_type = request.json.get("report_type")
    if report_type not in REPORT_TYPES:
        raise ApiError(400, "invalid_report_type", f"report_type must be one of: {', '.join(REPORT_TYPES)}")
    fmt = request.json.get("format", "csv")
    if fmt not in REPORT_FORMATS:
        raise ApiError(400, "invalid_format", "format must be csv or json.")
    filters = request.json.get("filters")
    if filters is not None and not isinstance(filters, dict):
        raise ApiError(400, "invalid_filters", "filters must be an object.")
    report = generate_report(
        report_type=report_type, org=request.org, user=_actor(request), fmt=fmt, filters=filters or {}
    )
    audit("report.generated", actor_id=request.auth.user_id, org_id=str(request.org.id),
          target_type="report", target_id=str(report.id),
          metadata={"report_type": report_type, "format": fmt, "rows": report.row_count}, request=request)
    return generated_report_dict(report), 201


@api_route(methods=("GET",), auth="user")
def reports_generated_list(request):
    """Download-center list: org reports (?org_slug=, perm reports.manage) or own."""
    from apps.platform.models import GeneratedReport

    org_slug = request.GET.get("org_slug")
    if org_slug:
        from apps.orgs.models import Membership, Organization
        from core.permissions import has_permission

        org = Organization.objects.filter(slug=org_slug, status__in=("active", "suspended")).first()
        if not org:
            raise ApiError(404, "not_found", "Organization not found.")
        if not request.auth.is_platform_admin:
            m = Membership.objects.filter(org_id=org.id, user_id=request.auth.user_id, status="active").first()
            if not m or not has_permission(m.role, str(org.id), "reports.manage"):
                raise ApiError(404, "not_found", "Organization not found.")
        qs = GeneratedReport.objects.filter(org_id=org.id).order_by("-created_at")
    else:
        qs = GeneratedReport.objects.filter(user_id=request.auth.user_id).order_by("-created_at")
    return paginate(request, qs, generated_report_dict)


def _can_download_report(request, report) -> bool:
    if request.auth.is_platform_admin:
        return True
    if report.user_id == request.auth.user_id:
        return True
    if report.org_id:
        from apps.orgs.models import Membership
        from core.permissions import has_permission

        m = Membership.objects.filter(org_id=report.org_id, user_id=request.auth.user_id, status="active").first()
        return bool(m and has_permission(m.role, str(report.org_id), "reports.manage"))
    return False


def _report_file_response(report) -> FileResponse:
    """Serve a generated report SAFELY: only files that resolve inside REPORTS_DIR."""
    import mimetypes
    from pathlib import Path

    reports_dir = Path(settings.REPORTS_DIR).resolve()
    name = Path(report.output_path).name  # basename kills any traversal attempt
    target = (reports_dir / name).resolve()
    if reports_dir != target.parent or not target.is_file():
        raise ApiError(404, "report_file_missing", "Report file is no longer available.")
    content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    resp = FileResponse(open(target, "rb"), content_type=content_type)
    resp["Content-Disposition"] = f'attachment; filename="{target.name}"'
    return resp


@api_route(methods=("GET",), auth="user")
def reports_generated_download(request, report_id):
    from apps.platform.models import GeneratedReport

    report = GeneratedReport.objects.filter(id=report_id).first()
    if not report or not _can_download_report(request, report):
        raise ApiError(404, "not_found", "Report not found.")
    return _report_file_response(report)


# --------------------------------------------------------------------------------------
# analytics — user scope (auth user)
# --------------------------------------------------------------------------------------


def _user_bookings(user):
    from apps.scheduling.models import Booking

    return Booking.objects.filter(host_user=user).exclude(status="hold")


@api_route(methods=("GET",), auth="user")
def analytics_user(request):
    """Caller-scoped analytics: ORM aggregates restricted to own bookings."""
    from django.db.models.functions import ExtractHour, ExtractIsoWeekDay, TruncDay

    from apps.platform.services.analytics import _range

    user_id = request.auth.user_id
    from_dt, to_dt = _range(_parse_date(request.GET.get("from")), _parse_date(request.GET.get("to")))

    qs = _user_bookings(_user_by_id(user_id))
    in_range = qs.filter(created_at__gte=from_dt, created_at__lt=to_dt)
    total = in_range.count()
    completed = in_range.filter(status="completed").count()
    cancelled = in_range.filter(status="cancelled").count()
    no_shows = in_range.filter(status="no_show").count()
    decided = completed + cancelled + no_shows
    upcoming = qs.filter(
        starts_at__gte=timezone.now(), status__in=("pending_approval", "confirmed")
    ).count()

    trends = [
        {
            "bucket": row["day"].isoformat() if hasattr(row["day"], "isoformat") else str(row["day"]),
            "bookings": row["bookings"],
            "completed": row["completed"],
            "cancelled": row["cancelled"],
            "no_shows": row["no_shows"],
        }
        for row in (
            in_range.annotate(day=TruncDay("created_at"))
            .values("day")
            .annotate(
                bookings=Count("id"),
                completed=Count("id", filter=Q(status="completed")),
                cancelled=Count("id", filter=Q(status="cancelled")),
                no_shows=Count("id", filter=Q(status="no_show")),
            )
            .order_by("day")
        )
    ]

    heatmap = [
        {"dow": row["dow"], "hour": row["hour"], "bookings": row["bookings"]}
        for row in (
            qs.annotate(dow=ExtractIsoWeekDay("starts_at"), hour=ExtractHour("starts_at"))
            .values("dow", "hour")
            .annotate(bookings=Count("id"))
            .order_by("dow", "hour")
        )
    ]

    event_types = [
        {"name": row["event_type__name"], "event_type": row["event_type__name"],
         "color": row["event_type__color"], "bookings": row["bookings"]}
        for row in (
            in_range.values("event_type__name", "event_type__color")
            .annotate(bookings=Count("id"))
            .order_by("-bookings")[:20]
        )
    ]

    cohorts = _user_attendee_cohorts(qs)

    return {
        "kpis": {
            "total_bookings": total,
            "completed_bookings": completed,
            "cancelled_bookings": cancelled,
            "no_show_bookings": no_shows,
            "no_show_rate": round(no_shows / decided * 100, 1) if decided else 0.0,
            "upcoming_bookings": upcoming,
            "range": {"from": from_dt.isoformat(), "to": to_dt.isoformat()},
        },
        "trends": trends,
        "heatmap": heatmap,
        "event_types": event_types,
        "cohorts": cohorts,
    }


def _user_by_id(user_id: str):
    from apps.accounts.models import User

    return User.objects.filter(id=user_id).first()


def _user_attendee_cohorts(qs) -> list[dict]:
    """Repeat-attendee retention for the caller's hosted bookings (ORM)."""
    # cohort = month of first booking per attendee email
    buckets: dict[str, dict] = {}
    for b in qs.order_by("created_at").iterator():
        if not b.attendee_email:
            continue
        month = b.created_at.strftime("%Y-%m")
        entry = buckets.setdefault(b.attendee_email, {"first": month, "count": 0})
        entry["count"] += 1
    cohort_map: dict[str, dict] = {}
    for email, entry in buckets.items():
        c = cohort_map.setdefault(entry["first"], {"attendees": 0, "repeat": 0})
        c["attendees"] += 1
        if entry["count"] > 1:
            c["repeat"] += 1
    return [
        {
            "bucket": month,
            "attendees": c["attendees"],
            "repeat_attendees": c["repeat"],
            "retention_pct": round(c["repeat"] / c["attendees"] * 100, 1) if c["attendees"] else 0.0,
        }
        for month, c in sorted(cohort_map.items())
    ]


@platform_org_route(methods=("GET",), perm="analytics.view")
def analytics_org(request, org_slug):
    """Full org analytics suite via apps.platform.services.analytics."""
    from apps.platform.services import analytics

    from_dt = _parse_date(request.GET.get("from"))
    to_dt = _parse_date(request.GET.get("to"))
    org_id = str(request.org.id)
    return {
        "kpis": analytics.kpis(org_id, from_dt, to_dt),
        "trends": analytics.booking_trends(org_id, from_dt, to_dt),
        "event_types": analytics.event_type_distribution(org_id, from_dt, to_dt),
        "heatmap": analytics.hour_heatmap(org_id, from_dt, to_dt),
        "funnel": analytics.funnel(org_id, from_dt, to_dt),
        "cohorts": analytics.cohorts(org_id, from_dt, to_dt),
        "team_performance": analytics.team_performance(org_id, from_dt, to_dt),
        "org_health": analytics.org_health(org_id),
    }


# --------------------------------------------------------------------------------------
# feature flag helper (shared by payments gating + impersonation)
# --------------------------------------------------------------------------------------


def _flag_enabled(key: str, org_id: str | None = None, user_id: str | None = None) -> bool:
    from apps.platform.models import FeatureFlag

    flag = FeatureFlag.objects.filter(key=key).first()
    if flag:
        if flag.is_enabled_globally:
            return True
        if org_id and str(org_id) in (flag.enabled_org_ids or []):
            return True
        if user_id and str(user_id) in (flag.enabled_user_ids or []):
            return True
        return False
    # no explicit flag row: fall back to declared system settings defaults
    return bool(get_setting(key))


# --------------------------------------------------------------------------------------
# platform admin — users
# --------------------------------------------------------------------------------------


def _admin_user_dict(u) -> dict:
    return _user_dict(u, {
        "tos_accepted_at": u.tos_accepted_at.isoformat() if u.tos_accepted_at else None,
        "privacy_accepted_at": u.privacy_accepted_at.isoformat() if u.privacy_accepted_at else None,
        "contact_email": u.contact_email,
        "job_title": u.job_title,
        "company": u.company,
        "last_login": u.last_login.isoformat() if u.last_login else None,
        "calendar_feed_token_set": bool(u.calendar_feed_token),
    })


@staff_route(methods=("GET",))
def admin_users_list(request):
    from apps.accounts.models import User

    qs = User.objects.all().order_by("-created_at")
    if q := request.GET.get("q"):
        qs = qs.filter(Q(email__icontains=q) | Q(full_name__icontains=q))
    if request.GET.get("status") == "suspended":
        qs = qs.filter(is_suspended=True)
    elif request.GET.get("status") == "active":
        qs = qs.filter(is_active=True, is_suspended=False)
    elif request.GET.get("status") == "disabled":
        qs = qs.filter(is_active=False)
    if request.GET.get("verified") in ("true", "1"):
        qs = qs.filter(email_verified=True)
    elif request.GET.get("verified") in ("false", "0"):
        qs = qs.filter(email_verified=False)
    if request.GET.get("2fa") in ("true", "1"):
        qs = qs.filter(is_2fa_enabled=True)
    elif request.GET.get("2fa") in ("false", "0"):
        qs = qs.filter(is_2fa_enabled=False)
    if request.GET.get("platform_admin") in ("true", "1"):
        qs = qs.filter(is_platform_admin=True)
    if joined_from := request.GET.get("joined_from"):
        dt = _parse_date(joined_from)
        qs = qs.filter(created_at__gte=dt)
    if joined_to := request.GET.get("joined_to"):
        dt = _parse_date(joined_to)
        qs = qs.filter(created_at__lte=dt)
    return paginate(request, qs, _admin_user_dict)


def _get_admin_user(request, user_id):
    from apps.accounts.models import User

    user = User.objects.filter(id=user_id).first()
    if not user:
        raise ApiError(404, "user_not_found", "User not found.")
    return user


@staff_route(methods=("GET",))
def admin_user_detail(request, user_id):
    from apps.accounts.models import UserLoginAttempt, UserSession
    from apps.orgs.models import Membership
    from apps.platform.models import AuditLog
    from apps.scheduling.models import Booking

    user = _get_admin_user(request, user_id)
    sessions = [
        {
            "id": str(s.id),
            "device": s.device,
            "ip": s.ip,
            "created_at": s.created_at.isoformat(),
            "last_seen_at": s.last_seen_at.isoformat(),
            "revoked": bool(s.revoked_at),
        }
        for s in UserSession.objects.filter(user=user).order_by("-created_at")[:20]
    ]
    login_history = [
        {"email": a.email, "success": a.success, "reason": a.reason, "ip": a.ip, "created_at": a.created_at.isoformat()}
        for a in UserLoginAttempt.objects.filter(email=user.email).order_by("-created_at")[:50]
    ]
    bookings = [
        {
            "id": str(b.id),
            "status": b.status,
            "starts_at": b.starts_at.isoformat(),
            "attendee_email": b.attendee_email,
            "event_type": b.event_type.name,
        }
        for b in Booking.objects.filter(host_user=user).select_related("event_type").order_by("-created_at")[:20]
    ]
    orgs = [
        {"org_id": str(m.org_id), "name": m.org.name, "slug": m.org.slug, "role": m.role, "status": m.status}
        for m in Membership.objects.filter(user=user).select_related("org")
    ]
    audits = [
        {"id": a.id, "action": a.action, "target_type": a.target_type, "created_at": a.created_at.isoformat()}
        for a in AuditLog.objects.filter(actor_user=user).order_by("-created_at")[:20]
    ]
    return {"user": _admin_user_dict(user), "sessions": sessions, "login_history": login_history,
            "bookings": bookings, "orgs": orgs, "audit": audits}


@staff_route(methods=("POST",))
def admin_user_action(request, user_id):
    from apps.accounts.services import clear_lockout

    user = _get_admin_user(request, user_id)
    action = request.json.get("action")
    admin_id = request.auth.user_id
    meta = {"action": action, "target_user": user.email}
    target = str(user.id)

    if action == "verify_email":
        user.email_verified = True
        user.save(update_fields=["email_verified"])
    elif action == "force_password_reset":
        from apps.accounts.models import AuthToken
        from core.mail import queue_email

        raw = secrets.token_urlsafe(24)
        AuthToken.objects.create(
            user=user, purpose="reset_password", token_hash=hash_token(raw),
            expires_at=utcnow() + timedelta(hours=24),
        )
        queue_email(
            key="reset_password",
            to_email=user.email,
            context={"reset_url": f"{settings.SITE_URL}/reset-password?token={raw}", "email": user.email},
            locale=user.language,
        )
        meta["token_sent"] = True
    elif action == "unlock":
        clear_lockout(user)
    elif action == "disable_2fa":
        user.is_2fa_enabled = False
        user.twofa_secret_enc = None
        user.twofa_confirmed_at = None
        user.recovery_codes = []
        user.save(update_fields=["is_2fa_enabled", "twofa_secret_enc", "twofa_confirmed_at", "recovery_codes"])
    elif action == "suspend":
        user.is_suspended = True
        user.suspended_at = utcnow()
        user.suspension_reason = request.json.get("reason") or "manual"
        user.save(update_fields=["is_suspended", "suspended_at", "suspension_reason"])
        # kill every live session — suspension must be effective immediately
        from apps.accounts.services import revoke_all_families

        revoke_all_families(target)
    elif action == "unsuspend":
        user.is_suspended = False
        user.suspended_at = None
        user.suspension_reason = ""
        user.save(update_fields=["is_suspended", "suspended_at", "suspension_reason"])
    elif action == "delete":
        user.is_active = False
        user.is_suspended = True
        user.suspension_reason = "deleted_by_admin"
        user.suspended_at = utcnow()
        user.save(update_fields=["is_active", "is_suspended", "suspension_reason", "suspended_at"])
        from apps.accounts.services import revoke_all_families

        revoke_all_families(target)
    elif action == "grant_platform_admin":
        from apps.control.permissions import require_scope

        require_scope(request, "operators.manage")  # superadmin only
        user.is_platform_admin = True
        user.is_staff = True
        user.save(update_fields=["is_platform_admin", "is_staff"])
    elif action == "revoke_platform_admin":
        from apps.control.permissions import require_scope

        require_scope(request, "operators.manage")  # superadmin only
        if target == admin_id:
            raise ApiError(400, "cannot_revoke_self", "You cannot revoke your own platform admin access.")
        user.is_platform_admin = False
        user.save(update_fields=["is_platform_admin"])
    elif action in ("revoke_sessions", "force_logout"):
        # "force_logout" kept as a UI-facing alias of revoke_sessions
        from apps.accounts.services import revoke_all_families

        revoke_all_families(target)
        meta["revoked"] = True
    else:
        raise ApiError(400, "unknown_action", f"Unknown action: {action}")

    audit_action = {
        "verify_email": "user.updated",
        "force_password_reset": "user.updated",
        "unlock": "user.updated",
        "disable_2fa": "user.updated",
        "suspend": "user.suspended",
        "unsuspend": "user.unsuspended",
        "delete": "user.deleted",
        "grant_platform_admin": "user.updated",
        "revoke_platform_admin": "user.updated",
        "revoke_sessions": "user.updated",
        "force_logout": "user.updated",
    }[action]
    audit(audit_action, actor_id=admin_id, target_type="user", target_id=target, metadata=meta, request=request)
    return {"action": action, "user": _admin_user_dict(user)}


@staff_route(methods=("POST",))
def admin_user_bulk(request):
    """POST /ctl/users/bulk — bulk operator actions.

    body: {"user_ids": [uuid...], "action": "suspend"|"unsuspend"|"revoke_sessions",
           "reason": str?}
    Caps at 200 users per call; every target is audited individually so the
    audit trail stays per-user searchable. Failures are reported per id, the
    loop never aborts the batch."""
    from apps.accounts.models import User
    from apps.accounts.services import revoke_all_families

    body = request.json
    ids = body.get("user_ids") or []
    action = body.get("action") or ""
    if not isinstance(ids, list) or not ids:
        raise ApiError(400, "invalid_request", "Field 'user_ids' must be a non-empty list.")
    if len(ids) > 200:
        raise ApiError(400, "batch_too_large", "Bulk operations are capped at 200 users per call.")
    if action not in ("suspend", "unsuspend", "revoke_sessions"):
        raise ApiError(400, "unknown_action",
                       "Supported bulk actions: suspend, unsuspend, revoke_sessions.")
    admin_id = request.auth.user_id
    results = []
    for raw_id in ids:
        user = User.objects.filter(id=str(raw_id)).first()
        if not user:
            results.append({"id": str(raw_id), "ok": False, "error": "not_found"})
            continue
        try:
            if action == "suspend":
                user.is_suspended = True
                user.suspended_at = utcnow()
                user.suspension_reason = body.get("reason") or "bulk_suspend"
                user.save(update_fields=["is_suspended", "suspended_at", "suspension_reason"])
                revoke_all_families(str(user.id))
            elif action == "unsuspend":
                user.is_suspended = False
                user.suspended_at = None
                user.suspension_reason = ""
                user.save(update_fields=["is_suspended", "suspended_at", "suspension_reason"])
            elif action == "revoke_sessions":
                revoke_all_families(str(user.id))
            audit(
                f"user.{action}" if action != "revoke_sessions" else "user.updated",
                actor_id=admin_id,
                target_type="user",
                target_id=str(user.id),
                metadata={"bulk": True, "action": action, "reason": body.get("reason") or ""},
                request=request,
            )
            results.append({"id": str(user.id), "ok": True, "email": user.email})
        except Exception as exc:  # noqa: BLE001 — one bad row must not kill the batch
            results.append({"id": str(raw_id), "ok": False, "error": str(exc)})
    ok_count = sum(1 for r in results if r["ok"])
    return {"action": action, "total": len(results), "succeeded": ok_count, "results": results}


@staff_route(methods=("POST",), scope="users.impersonate")
def admin_user_impersonate(request, user_id):
    from aether_shared import jwt as shared_jwt

    from apps.accounts.models import User

    target = _get_admin_user(request, user_id)
    if not target.is_active or target.is_suspended:
        raise ApiError(409, "user_not_active", "Cannot impersonate an inactive or suspended user.")
    if str(target.id) == request.auth.user_id:
        raise ApiError(400, "cannot_impersonate_self", "You cannot impersonate yourself.")
    if not _flag_enabled("impersonation_enabled"):
        raise ApiError(403, "impersonation_disabled", "Impersonation is disabled.")
    # 4.1: impersonation tokens are session-bound to the ADMIN's session.
    # Ending the admin session (logout, revoke_sessions, password change)
    # immediately ends every impersonation started from it; the 30-minute
    # TTL still bounds unattended tokens.
    admin_sid = getattr(request.auth, "session_id", None)
    token = shared_jwt.issue_token(typ="impersonate", sub=str(target.id), act=request.auth.user_id,
                                   sid=admin_sid, ttl_seconds=30 * 60)
    audit("auth.impersonation_started", actor_id=request.auth.user_id, target_type="user",
          target_id=str(target.id), metadata={"ttl_minutes": 30, "target_email": target.email}, request=request)
    return {"token": token, "user": _admin_user_dict(target)}


@api_route(methods=("POST",), auth="user")
def impersonation_stop(request):
    """Frontend re-logs-in as admin afterwards; this only records the stop."""
    if request.auth is None or request.auth.typ != "impersonate":
        raise ApiError(400, "not_impersonating", "No active impersonation session.")
    audit("auth.impersonation_stopped", actor_id=request.auth.user_id,
          target_type="user", target_id=str(request.auth.user_id),
          metadata={"admin_user_id": request.auth.impersonated_by}, request=request)
    return {"stopped": True}


# --------------------------------------------------------------------------------------
# platform admin — orgs
# --------------------------------------------------------------------------------------


def _admin_org_dict(o, extra: dict | None = None) -> dict:
    data = {
        "id": str(o.id),
        "name": o.name,
        "slug": o.slug,
        "plan": "standard",
        "status": o.status,
        "owner_id": str(o.owner_id),
        "custom_domain": o.custom_domain,
        "created_at": o.created_at.isoformat(),
        "deleted_at": o.deleted_at.isoformat() if o.deleted_at else None,
    }
    if extra:
        data.update(extra)
    return data


@staff_route(methods=("GET",))
def admin_orgs_list(request):
    from apps.orgs.models import Organization

    qs = Organization.objects.all().order_by("-created_at")
    if q := request.GET.get("q"):
        qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q))
    if status := request.GET.get("status"):
        qs = qs.filter(status=status)
    if plan := request.GET.get("plan"):
        qs = qs.filter(plan=plan)
    return paginate(request, qs, _admin_org_dict)


def _get_admin_org(request, org_id):
    from apps.orgs.models import Organization

    org = Organization.objects.filter(id=org_id).first()
    if not org:
        raise ApiError(404, "org_not_found", "Organization not found.")
    return org


@staff_route(methods=("GET",))
def admin_org_detail(request, org_id):
    from apps.orgs.models import Membership, Team
    from apps.platform.models import AuditLog
    from apps.platform.services import analytics
    from apps.scheduling.models import Booking, EventType

    org = _get_admin_org(request, org_id)
    return {
        "org": _admin_org_dict(org),
        "members": [
            {"id": str(m.id), "user_id": str(m.user_id), "email": m.user.email, "role": m.role, "status": m.status}
            for m in Membership.objects.filter(org=org).select_related("user")
        ],
        "teams": [
            {"id": str(t.id), "name": t.name, "slug": t.slug, "status": t.status}
            for t in Team.objects.filter(org=org, deleted_at__isnull=True)
        ],
        "bookings": {"total": Booking.objects.filter(org=org).count()},
        "event_types": {"total": EventType.objects.filter(org=org, deleted_at__isnull=True).count()},
        # Keep API-facing plan labels aligned with the current profile name.
        "plan": "standard",
        "audit": [
            {"id": a.id, "action": a.action, "target_id": a.target_id, "created_at": a.created_at.isoformat()}
            for a in AuditLog.objects.filter(org=org).order_by("-created_at")[:20]
        ],
        "analytics": {
            "kpis": analytics.kpis(str(org.id), None, None),
            "org_health": analytics.org_health(str(org.id)),
        },
    }


@staff_route(methods=("POST",), scope="orgs.manage")
def admin_org_action(request, org_id):
    from apps.orgs.models import Organization

    org = _get_admin_org(request, org_id)
    action = request.json.get("action")
    admin_id = request.auth.user_id
    if action == "suspend":
        org.status = "suspended"
        audit_action = "org.suspended"
    elif action == "unsuspend":
        org.status = "active"
        audit_action = "org.unsuspended"
    elif action == "delete":
        from apps.control.permissions import require_scope

        require_scope(request, "orgs.delete")  # destructive: superadmin only
        org.status = "deleted"
        org.deleted_at = utcnow()
        audit_action = "org.deleted"
    elif action == "change_plan":
        # Legacy plan mutation is retained as a compatibility action.
        audit_action = "org.updated"
    else:
        raise ApiError(400, "unknown_action", f"Unknown action: {action}")
    org.save()
    audit(audit_action, actor_id=admin_id, target_type="org", target_id=str(org.id),
          metadata={"action": action, "slug": org.slug}, request=request)
    return {"action": action, "org": _admin_org_dict(org)}


# --------------------------------------------------------------------------------------
# platform admin — teams / bookings / event types / resources
# --------------------------------------------------------------------------------------


@staff_route(methods=("GET",))
def admin_teams_list(request):
    from apps.orgs.models import Team

    qs = Team.objects.filter(deleted_at__isnull=True).select_related("org").order_by("-created_at")
    if q := request.GET.get("q"):
        qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q))
    if org := request.GET.get("org"):
        qs = qs.filter(org_id=org)

    def team_dict(t) -> dict:
        return {
            "id": str(t.id), "org_id": str(t.org_id), "org_slug": t.org.slug,
            "name": t.name, "slug": t.slug, "status": t.status,
            "member_count": t.memberships.count(), "created_at": t.created_at.isoformat(),
        }

    return paginate(request, qs, team_dict)


@staff_route(methods=("GET",))
def admin_bookings_list(request):
    from apps.scheduling.models import Booking

    qs = Booking.objects.select_related("event_type", "host_user", "org").order_by("-created_at")
    if status := request.GET.get("status"):
        qs = qs.filter(status=status)
    if org := request.GET.get("org"):
        qs = qs.filter(org_id=org)
    if q := request.GET.get("q"):
        qs = qs.filter(Q(attendee_email__icontains=q) | Q(attendee_name__icontains=q))

    def booking_dict(b) -> dict:
        return {
            "id": str(b.id), "org_id": str(b.org_id), "org_slug": b.org.slug,
            "event_type": b.event_type.name, "host_email": b.host_user.email,
            "status": b.status, "starts_at": b.starts_at.isoformat(),
            "attendee_name": b.attendee_name, "attendee_email": b.attendee_email,
            "created_at": b.created_at.isoformat(),
        }

    return paginate(request, qs, booking_dict)


@staff_route(methods=("POST",))
def admin_booking_action(request, booking_id):
    from apps.platform.models import OutboxEvent
    from apps.scheduling.models import Booking, BookingEvent, BookingResource

    booking = Booking.objects.select_related("event_type", "host_user").filter(id=booking_id).first()
    if not booking:
        raise ApiError(404, "booking_not_found", "Booking not found.")
    action = request.json.get("action")
    admin_id = request.auth.user_id
    now = utcnow()

    if action == "cancel":
        if booking.status in ("cancelled", "completed", "no_show"):
            raise ApiError(409, "booking_final_state", f"Booking is already {booking.status}.")
        booking.status = "cancelled"
        booking.cancelled_at = now
        booking.cancelled_by_id = admin_id
        booking.cancellation_reason = request.json.get("reason") or "cancelled_by_platform_admin"
        booking.save(update_fields=["status", "cancelled_at", "cancelled_by", "cancellation_reason"])
        BookingResource.objects.filter(booking=booking, is_active=True).update(is_active=False)
        BookingEvent.objects.create(
            booking=booking, event_type="cancelled", actor_user_id=admin_id,
            metadata={"by": "platform_admin", "reason": booking.cancellation_reason},
        )
        OutboxEvent.objects.create(event_type="webhook.dispatch", payload={
            "org_id": str(booking.org_id), "event": "booking.cancelled",
            "booking": {"id": str(booking.id), "status": "cancelled"},
        })
        audit_action = "booking.cancelled"
    elif action == "mark_completed":
        booking.status = "completed"
        booking.completed_at = now
        booking.save(update_fields=["status", "completed_at"])
        BookingEvent.objects.create(booking=booking, event_type="completed", actor_user_id=admin_id,
                                    metadata={"by": "platform_admin"})
        audit_action = "booking.completed"
    elif action == "mark_no_show":
        booking.status = "no_show"
        booking.no_show_at = now
        booking.save(update_fields=["status", "no_show_at"])
        BookingEvent.objects.create(booking=booking, event_type="no_show", actor_user_id=admin_id,
                                    metadata={"by": "platform_admin"})
        audit_action = "booking.no_show"
    else:
        raise ApiError(400, "unknown_action", f"Unknown action: {action}")

    audit(audit_action, actor_id=admin_id, org_id=str(booking.org_id), target_type="booking",
          target_id=str(booking.id), metadata={"action": action}, request=request)
    return {"action": action, "booking": {"id": str(booking.id), "status": booking.status}}


@staff_route(methods=("GET",))
def admin_event_types_list(request):
    from apps.scheduling.models import EventType

    qs = EventType.objects.select_related("org").order_by("-created_at")
    if org := request.GET.get("org"):
        qs = qs.filter(org_id=org)
    if status := request.GET.get("status"):
        qs = qs.filter(status=status)

    def et_dict(e) -> dict:
        return {
            "id": str(e.id), "org_id": str(e.org_id), "org_slug": e.org.slug,
            "name": e.name, "slug": e.slug, "status": e.status,
            "visibility": e.visibility, "duration_minutes": e.duration_minutes,
            "created_at": e.created_at.isoformat(),
        }

    return paginate(request, qs, et_dict)


@staff_route(methods=("POST",))
def admin_event_type_action(request, event_type_id):
    from apps.scheduling.models import EventType

    et = EventType.objects.filter(id=event_type_id).first()
    if not et:
        raise ApiError(404, "event_type_not_found", "Event type not found.")
    action = request.json.get("action")
    if action == "archive":
        et.status = "archived"
    elif action == "unarchive":
        et.status = "active"
        if et.visibility == "hidden":
            et.visibility = "public"
    elif action in ("disable", "force_disable"):
        et.status = "archived"
        et.visibility = "hidden"
    else:
        raise ApiError(400, "unknown_action", f"Unknown action: {action}")
    et.save(update_fields=["status", "visibility"])
    audit("event_type.updated", actor_id=request.auth.user_id, org_id=str(et.org_id),
          target_type="event_type", target_id=str(et.id), metadata={"action": action, "slug": et.slug},
          request=request)
    return {"action": action, "event_type": {"id": str(et.id), "status": et.status, "visibility": et.visibility}}


@staff_route(methods=("GET",))
def admin_resources_list(request):
    from apps.scheduling.models import Resource

    qs = Resource.objects.select_related("org").order_by("-created_at")
    if org := request.GET.get("org"):
        qs = qs.filter(org_id=org)
    if status := request.GET.get("status"):
        qs = qs.filter(status=status)

    def res_dict(r) -> dict:
        return {
            "id": str(r.id), "org_id": str(r.org_id), "org_slug": r.org.slug,
            "name": r.name, "type": r.type, "status": r.status, "capacity": r.capacity,
        }

    return paginate(request, qs, res_dict)


@staff_route(methods=("POST",))
def admin_resource_action(request, resource_id):
    from apps.scheduling.models import Resource

    res = Resource.objects.filter(id=resource_id).first()
    if not res:
        raise ApiError(404, "resource_not_found", "Resource not found.")
    action = request.json.get("action")
    if action == "disable":
        res.status = "disabled"
        res.save(update_fields=["status"])
    elif action == "delete":
        res.deleted_at = utcnow()
        res.status = "disabled"
        res.save(update_fields=["deleted_at", "status"])
    else:
        raise ApiError(400, "unknown_action", f"Unknown action: {action}")
    audit("resource.updated", actor_id=request.auth.user_id, org_id=str(res.org_id),
          target_type="resource", target_id=str(res.id), metadata={"action": action}, request=request)
    return {"action": action, "resource": {"id": str(res.id), "status": res.status}}


# Payment administration endpoints are not exposed by this API surface.


# --------------------------------------------------------------------------------------
# platform admin — audit / security events
# --------------------------------------------------------------------------------------


def _admin_audit_dict(a) -> dict:
    return {
        "id": a.id, "action": a.action,
        "actor_user_id": str(a.actor_user_id) if a.actor_user_id else None,
        "actor_email": a.actor_user.email if a.actor_user else None,
        "org_id": str(a.org_id) if a.org_id else None,
        "target_type": a.target_type, "target_id": a.target_id,
        "metadata": a.metadata, "ip": a.ip, "created_at": a.created_at.isoformat(),
    }


def _audit_queryset(request):
    from apps.platform.models import AuditLog

    qs = AuditLog.objects.select_related("actor_user", "org").order_by("-created_at")
    if action := request.GET.get("action"):
        qs = qs.filter(action=action)
    if actor := request.GET.get("actor_user_id"):
        qs = qs.filter(actor_user_id=actor)
    if org := request.GET.get("org"):
        qs = qs.filter(org_id=org)
    if q := request.GET.get("q"):
        qs = qs.filter(Q(metadata__icontains=q) | Q(action__icontains=q) | Q(target_id__icontains=q))
    if date_from := request.GET.get("date_from"):
        qs = qs.filter(created_at__gte=_parse_date(date_from))
    if date_to := request.GET.get("date_to"):
        qs = qs.filter(created_at__lte=_parse_date(date_to))
    return qs


@staff_route(methods=("GET",))
def admin_audit_list(request):
    qs = _audit_queryset(request)
    if request.GET.get("format") == "csv":
        from apps.platform.services.reports import stream_csv

        rows = []
        for a in qs[:5000]:
            rows.append({
                "id": a.id, "action": a.action, "actor_email": a.actor_user.email if a.actor_user else "",
                "org_id": str(a.org_id) if a.org_id else "", "target_type": a.target_type,
                "target_id": a.target_id, "ip": a.ip or "", "created_at": a.created_at.isoformat(),
            })
        return stream_csv(rows, "audit-export.csv")
    return paginate(request, qs, _admin_audit_dict)


@staff_route(methods=("GET",))
def admin_security_events(request):
    qs = _audit_queryset(request).filter(action="security.event")
    return paginate(request, qs, _admin_audit_dict)


# --------------------------------------------------------------------------------------
# platform admin — system settings / feature flags / legal / pricing / CMS
# --------------------------------------------------------------------------------------


@staff_route(methods=("GET", "PATCH"), scope="settings.manage")
def admin_system_settings(request):
    from apps.platform.services.settings_service import all_settings, set_setting

    if request.method == "GET":
        return {"settings": all_settings()}
    if not request.json:
        raise ApiError(400, "nothing_to_update", "Provide at least one setting key.")
    for key, value in request.json.items():
        if not isinstance(key, str) or len(key) > 64:
            raise ApiError(400, "invalid_key", "Setting keys must be strings up to 64 chars.")
        set_setting(key, value)
    audit("system.settings_changed", actor_id=request.auth.user_id,
          target_type="system_settings", target_id=",".join(list(request.json.keys())[:10]),
          metadata={"keys": list(request.json.keys())}, request=request)
    return {"settings": all_settings()}


@staff_route(methods=("GET",), scope="settings.manage")
def admin_feature_flags_list(request):
    from apps.platform.models import FeatureFlag

    items = [
        {
            "key": f.key, "description": f.description,
            "is_enabled_globally": f.is_enabled_globally,
            "enabled_org_ids": f.enabled_org_ids or [],
            "enabled_user_ids": f.enabled_user_ids or [],
            "updated_at": f.updated_at.isoformat(),
        }
        for f in FeatureFlag.objects.all().order_by("key")
    ]
    return {"items": items, "total": len(items)}


@staff_route(methods=("PATCH",), scope="settings.manage")
def admin_feature_flag_update(request, key):
    from apps.platform.models import FeatureFlag

    if not isinstance(key, str) or len(key) > 64:
        raise ApiError(400, "invalid_key", "Invalid feature flag key.")
    flag = FeatureFlag.objects.filter(key=key).first()
    changed = []
    if flag is None:
        flag = FeatureFlag(key=key, description=request.json.get("description", ""))
        changed.append("created")
    if "description" in request.json:
        flag.description = str(request.json["description"])
        changed.append("description")
    if "is_enabled_globally" in request.json:
        if not isinstance(request.json["is_enabled_globally"], bool):
            raise ApiError(400, "invalid_field", "is_enabled_globally must be a boolean.")
        flag.is_enabled_globally = request.json["is_enabled_globally"]
        changed.append("is_enabled_globally")
    if "enabled_org_ids" in request.json:
        if not isinstance(request.json["enabled_org_ids"], list):
            raise ApiError(400, "invalid_field", "enabled_org_ids must be a list.")
        flag.enabled_org_ids = request.json["enabled_org_ids"]
        changed.append("enabled_org_ids")
    if "enabled_user_ids" in request.json:
        if not isinstance(request.json["enabled_user_ids"], list):
            raise ApiError(400, "invalid_field", "enabled_user_ids must be a list.")
        flag.enabled_user_ids = request.json["enabled_user_ids"]
        changed.append("enabled_user_ids")
    flag.save()
    audit("feature_flag.toggled", actor_id=request.auth.user_id, target_type="feature_flag",
          target_id=key, metadata={"changes": changed,
                                   "is_enabled_globally": flag.is_enabled_globally}, request=request)
    return {
        "key": flag.key, "description": flag.description,
        "is_enabled_globally": flag.is_enabled_globally,
        "enabled_org_ids": flag.enabled_org_ids or [],
        "enabled_user_ids": flag.enabled_user_ids or [],
    }


@staff_route(methods=("GET",), scope="settings.manage")
def admin_legal_pages(request):
    from apps.platform.models import LegalPage

    items = [
        {"slug": p.slug, "title": p.title, "body_md": p.body_md, "updated_at": p.updated_at.isoformat()}
        for p in LegalPage.objects.all().order_by("slug")
    ]
    return {"items": items, "total": len(items)}


@staff_route(methods=("PATCH",), scope="settings.manage")
def admin_legal_page_update(request, slug):
    from apps.platform.models import LegalPage

    if not slug or len(slug) > 64:
        raise ApiError(400, "invalid_slug", "Invalid legal page slug.")
    page = LegalPage.objects.filter(slug=slug).first()
    if page is None:
        title = request.json.get("title") or slug.replace("-", " ").title()
        page = LegalPage(slug=slug, title=title, body_md="")
    if "title" in request.json:
        page.title = str(request.json["title"])
    if "body_md" in request.json:
        if not isinstance(request.json["body_md"], str):
            raise ApiError(400, "invalid_field", "body_md must be a string.")
        page.body_md = request.json["body_md"]
    page.save()
    audit("legal_page.updated", actor_id=request.auth.user_id, target_type="legal_page",
          target_id=slug, metadata={"title": page.title}, request=request)
    return {"slug": page.slug, "title": page.title, "body_md": page.body_md, "updated_at": page.updated_at.isoformat()}


# Pricing-plan administration endpoints are not exposed by this API surface.


def _testimonial_dict(t) -> dict:
    return {
        "id": t.id, "author": t.author, "org_name": t.org_name, "body": t.body,
        "is_published": t.is_published, "sort_order": t.sort_order,
    }


@staff_route(methods=("GET", "POST"), scope="settings.manage")
def admin_cms_testimonials(request):
    from apps.platform.models import CmsTestimonial

    if request.method == "GET":
        qs = CmsTestimonial.objects.all()
        return {"items": [_testimonial_dict(t) for t in qs], "total": qs.count()}
    author = (request.json.get("author") or "").strip()
    body = (request.json.get("body") or "").strip()
    if not author or not body:
        raise ApiError(400, "missing_field", "Fields 'author' and 'body' are required.")
    t = CmsTestimonial.objects.create(
        author=author, body=body,
        org_name=request.json.get("org_name", ""),
        is_published=bool(request.json.get("is_published", True)),
        sort_order=int(request.json.get("sort_order", 0)),
    )
    audit("testimonial.created", actor_id=request.auth.user_id, target_type="testimonial",
          target_id=str(t.id), metadata={"author": author}, request=request)
    return _testimonial_dict(t), 201


@staff_route(methods=("PATCH", "DELETE"), scope="settings.manage")
def admin_cms_testimonial_detail(request, testimonial_id):
    from apps.platform.models import CmsTestimonial

    t = CmsTestimonial.objects.filter(id=testimonial_id).first()
    if not t:
        raise ApiError(404, "testimonial_not_found", "Testimonial not found.")
    if request.method == "DELETE":
        audit("testimonial.deleted", actor_id=request.auth.user_id, target_type="testimonial",
              target_id=str(t.id), request=request)
        t.delete()
        return _no_content()
    for field in ("author", "org_name", "body", "is_published", "sort_order"):
        if field in request.json:
            setattr(t, field, request.json[field])
    t.save()
    audit("testimonial.updated", actor_id=request.auth.user_id, target_type="testimonial",
          target_id=str(t.id), request=request)
    return _testimonial_dict(t)


# --------------------------------------------------------------------------------------
# platform admin — analytics overview / charts / search / system health / export
# --------------------------------------------------------------------------------------


@staff_route(methods=("GET",))
def admin_analytics_overview(request):
    from apps.platform.models import OutboxEvent
    from apps.platform.services import analytics
    from core.health import full_health

    from_dt = _parse_date(request.GET.get("from"))
    to_dt = _parse_date(request.GET.get("to"))
    org = request.GET.get("org")
    _, health = full_health()
    return {
        "kpis": analytics.kpis(org, from_dt, to_dt),
        "recent_signups": [
            {"email": r.get("email"), "full_name": r.get("full_name"),
             "created_at": r["created_at"].isoformat() if getattr(r.get("created_at"), "isoformat", None) else r.get("created_at")}
            for r in analytics.recent_signups()
        ],
        "recent_bookings": [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}
            for row in analytics.recent_bookings(org)
        ],
        "system_health": {"status": health["status"], "components": health["components"]},
        "outbox_pending": OutboxEvent.objects.filter(status="pending").count(),
    }


CHART_NAMES = (
    "booking_trends", "user_growth", "org_growth", "event_type_distribution",
    "hour_heatmap", "funnel", "cohorts", "team_performance", "cancellations",
)


@staff_route(methods=("GET",))
def admin_analytics_charts(request):
    from apps.platform.services import analytics

    name = request.GET.get("name")
    if name not in CHART_NAMES:
        raise ApiError(400, "unknown_chart", f"name must be one of: {', '.join(CHART_NAMES)}")
    from_dt = _parse_date(request.GET.get("from"))
    to_dt = _parse_date(request.GET.get("to"))
    org = request.GET.get("org") or None

    if name == "booking_trends":
        data = analytics.booking_trends(org, from_dt, to_dt)
    elif name == "user_growth":
        data = analytics.user_growth(from_dt, to_dt)
    elif name == "org_growth":
        data = analytics.org_growth(from_dt, to_dt)
    elif name == "event_type_distribution":
        data = analytics.event_type_distribution(org, from_dt, to_dt)
    elif name == "hour_heatmap":
        data = analytics.hour_heatmap(org, from_dt, to_dt)
    elif name == "funnel":
        data = analytics.funnel(org, from_dt, to_dt)
    elif name == "cohorts":
        data = analytics.cohorts(org, from_dt, to_dt)
    elif name == "team_performance":
        data = analytics.team_performance(org, from_dt, to_dt)
    else:  # cancellations — the cancellation slice of booking trends
        data = [
            {"bucket": t["bucket"], "cancelled": t["cancelled"], "cancellation_rate": t["cancellation_rate"]}
            for t in analytics.booking_trends(org, from_dt, to_dt)
        ]
    return {"name": name, "data": data}


@staff_route(methods=("GET",))
def admin_search(request):
    q = (request.GET.get("q") or "").strip()
    if not q:
        raise ApiError(400, "missing_query", "Query parameter 'q' is required.")

    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.scheduling.models import Booking, EventType

    users = [
        {"type": "user", "id": str(u.id), "label": u.email}
        for u in User.objects.filter(Q(email__icontains=q) | Q(full_name__icontains=q))[:10]
    ]
    orgs = [
        {"type": "organization", "id": str(o.id), "label": f"{o.name} ({o.slug})"}
        for o in Organization.objects.filter(Q(name__icontains=q) | Q(slug__icontains=q))[:10]
    ]
    bookings = [
        {"type": "booking", "id": str(b.id), "label": f"{b.attendee_name} <{b.attendee_email}>"}
        for b in Booking.objects.filter(Q(attendee_email__icontains=q) | Q(attendee_name__icontains=q))[:10]
    ]
    event_types = [
        {"type": "event_type", "id": str(e.id), "label": e.name}
        for e in EventType.objects.filter(name__icontains=q)[:10]
    ]
    return {"users": users, "organizations": orgs, "bookings": bookings, "event_types": event_types}


@staff_route(methods=("GET",))
def admin_system_health(request):
    from apps.platform.models import OutboxEvent
    from core.health import full_health

    _, payload = full_health()
    from core.ratelimit import redis_client

    try:
        queue_depth = redis_client().llen("celery")
    except Exception:  # noqa: BLE001
        queue_depth = None
    payload["outbox_pending"] = OutboxEvent.objects.filter(status="pending").count()
    payload["celery_queue_depth"] = queue_depth
    return payload


@staff_route(methods=("POST",), scope="reports.view")
def admin_export(request):
    """Full platform export: zip of JSON files into REPORTS_DIR + GeneratedReport row."""
    import json as jsonlib
    import zipfile
    from pathlib import Path

    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.platform.models import GeneratedReport
    from apps.scheduling.models import Booking, EventType

    from apps.platform.services.reports import _safe_report_path

    stamp = utcnow().strftime("%Y%m%dT%H%M%S")
    filename = f"platform-export-{stamp}.zip"
    target = _safe_report_path(filename)

    orgs = [_admin_org_dict(o) for o in Organization.objects.all()]
    users = [_admin_user_dict(u) for u in User.objects.all()]
    bookings = [
        {"id": str(b.id), "org_id": str(b.org_id), "status": b.status,
         "starts_at": b.starts_at.isoformat(), "attendee_email": b.attendee_email}
        for b in Booking.objects.all()[:50000]
    ]
    event_types = [
        {"id": str(e.id), "org_id": str(e.org_id), "name": e.name, "slug": e.slug, "status": e.status}
        for e in EventType.objects.all()[:50000]
    ]

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in (
            ("orgs.json", orgs), ("users.json", users), ("bookings.json", bookings),
            ("event_types.json", event_types),
        ):
            zf.writestr(name, jsonlib.dumps(data, default=str))

    report = GeneratedReport.objects.create(
        report_type="org_export", format="zip", filters={"scope": "platform"},
        output_path=target.name, row_count=len(orgs) + len(users) + len(bookings) + len(event_types),
    )
    audit("export.requested", actor_id=request.auth.user_id, target_type="report",
          target_id=str(report.id), metadata={"file": target.name}, request=request)
    return {"id": str(report.id), "file": target.name}, 201
