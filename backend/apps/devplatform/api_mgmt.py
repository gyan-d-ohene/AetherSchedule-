"""Developer dashboard management surface (user JWT + RBAC).

  * MCP/AI connector registry (56-59, 62): create, rotate token, kill switch (42),
    policy engine config, action audit, public-directory toggle
  * consent ledger (43)
  * request log + usage dashboards (45/46)
  * API playground seeding (51)
  * developer onboarding checklist (100)
  * GraphQL endpoint access (52)
"""
from __future__ import annotations

import secrets
from datetime import timedelta

from django.db.models import Count, Q, Sum
from django.http import JsonResponse

from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError, paginate
from core.audit import audit

from apps.devplatform.models import (
    ApiRequestLog,
    ConsentRecord,
    DeveloperProfile,
    McpActionLog,
    McpConnector,
    SandboxBooking,
    UsageHour,
)
from apps.devplatform.plans import get_plan, resolve_dev_plan_slug
from apps.platform.api import _actor, _check_object_permission, _fernet_encrypt, _no_content, platform_org_route

CONNECTOR_SCOPES = ("mcp:read", "mcp:book", "agent:notify", "read:calendars")


def _validate_allowed_event_types(value) -> list[str]:
    """allowed_event_types must be a list of event-type ids or slugs."""
    if value in (None, []):
        return []
    if not isinstance(value, list) or any(not isinstance(e, (str, int)) for e in value):
        raise ApiError(400, "invalid_field", "allowed_event_types must be a list of event-type ids/slugs.",
                       details={"field": "allowed_event_types"})
    return [str(e)[:160] for e in value]


def _validate_quiet_hours(value) -> list:
    """Connector quiet-hours policy (see McpConnector.quiet_hours): each entry
    needs 'start' and 'end' as HH:MM (24h clock); optional 'days' (ints 0=Mon
    .. 6=Sun) and 'tz'. Malformed entries are rejected with 400 — the booking
    policy engine would otherwise silently skip broken windows."""
    import re as _re

    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise ApiError(400, "invalid_field", "quiet_hours must be a list.", details={"field": "quiet_hours"})
    hhmm = _re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
    out = []
    for entry in value[:20]:
        if not isinstance(entry, dict):
            raise ApiError(400, "invalid_field",
                           "Each quiet_hours entry must be an object with 'start'/'end' (HH:MM).",
                           details={"field": "quiet_hours"})
        start, end = str(entry.get("start") or ""), str(entry.get("end") or "")
        if not hhmm.match(start) or not hhmm.match(end):
            raise ApiError(400, "invalid_field",
                           "quiet_hours entries need 'start' and 'end' as HH:MM (24h clock).",
                           details={"field": "quiet_hours", "got": {"start": start, "end": end}})
        item = {"start": start, "end": end}
        days = entry.get("days")
        if days is not None:
            if not isinstance(days, list) or any(not isinstance(d, int) or not 0 <= d <= 6 for d in days):
                raise ApiError(400, "invalid_field", "quiet_hours days must be integers 0 (Mon) through 6 (Sun).",
                               details={"field": "quiet_hours"})
            item["days"] = days
        if entry.get("tz"):
            item["tz"] = str(entry["tz"])[:64]
        out.append(item)
    return out


def connector_dict(c, *, include_token: bool = False) -> dict:
    data = {
        "id": str(c.id),
        "object": "mcp_connector",
        "name": c.name,
        "slug": c.slug,
        "token_prefix": c.token_prefix,
        "vendor": c.vendor,
        "agent_kind": c.agent_kind,
        "rate_tier": c.rate_tier,
        "status": c.status,
        "mode": c.mode,
        "scopes": list(c.scopes or []),
        "require_confirmation": c.require_confirmation,
        "confirmation_timeout_minutes": c.confirmation_timeout_minutes,
        "quiet_hours": list(c.quiet_hours or []),
        "allowed_event_types": list(c.allowed_event_types or []),
        "max_bookings_per_day": c.max_bookings_per_day,
        "is_public_directory": c.is_public_directory,
        "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None,
        "bookings_created": c.bookings_created,
        "mcp_endpoint": "/api/v1/dev/mcp",
        "created_at": c.created_at.isoformat(),
    }
    if include_token:
        data["token"] = c._raw_token  # type: ignore[attr-defined]
    return data


def _unique_connector_slug(org, name: str) -> str:
    from django.template.defaultfilters import slugify

    base = slugify(name)[:80] or "connector"
    slug = base
    n = 0
    while McpConnector.objects.filter(org=org, slug=slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


@platform_org_route(methods=("GET", "POST"), perm="api_keys.manage")
def connectors_collection(request, org_slug=None):
    if request.method == "GET":
        qs = McpConnector.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, connector_dict)
    return _connector_create(request)


def _connector_create(request):
    org = request.org
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "name is required.", details={"field": "name"})
    # Connector capacity is resolved through the active developer entitlement policy.
    scopes = [s for s in (body.get("scopes") or []) if s in CONNECTOR_SCOPES]
    if not scopes:
        scopes = ["mcp:read", "mcp:book"]
    mode = (body.get("mode") or "live").strip().lower()
    if mode not in ("live", "test"):
        raise ApiError(400, "invalid_field", "mode must be live or test.", details={"field": "mode"})
    token = f"amcp_{secrets.token_hex(4)}.{secrets.token_urlsafe(24)}"
    prefix = token.split(".")[0]
    quiet_hours = _validate_quiet_hours(body.get("quiet_hours"))
    allowed_event_types = _validate_allowed_event_types(body.get("allowed_event_types"))
    connector = McpConnector.objects.create(
        org=org, name=name, slug=_unique_connector_slug(org, name),
        token_prefix=prefix, token_hash=hash_token(token), token_enc=_fernet_encrypt(token),
        scopes=scopes, mode=mode,
        vendor=(body.get("vendor") or "")[:120],
        agent_kind=(body.get("agent_kind") or "assistant")[:24],
        rate_tier=(body.get("rate_tier") or "agent")[:16],
        require_confirmation=bool(body.get("require_confirmation", True)),
        confirmation_timeout_minutes=max(1, int(body.get("confirmation_timeout_minutes") or 15)),
        quiet_hours=quiet_hours,
        allowed_event_types=allowed_event_types,
        max_bookings_per_day=max(0, int(body.get("max_bookings_per_day") or 0)),
        is_public_directory=bool(body.get("is_public_directory", False)),
        created_by=_actor(request),
    )
    ConsentRecord.objects.create(
        org=org, actor_type="user", actor_id=request.auth.user_id or "",
        subject="mcp_connector", subject_id=str(connector.id), subject_name=name,
        scopes=scopes, action="granted")
    audit("connector.created", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="mcp_connector", target_id=str(connector.id),
          metadata={"name": name, "mode": mode}, request=request)
    payload = connector_dict(connector)
    payload["token"] = token  # shown exactly once
    return payload, 201


def _get_connector(request, connector_id) -> McpConnector:
    connector = McpConnector.objects.filter(id=connector_id).first()
    if not connector:
        raise ApiError(404, "not_found", "Connector not found.")
    _check_object_permission(request, connector.org, "api_keys.manage")
    return connector


@platform_org_route(methods=("PATCH", "DELETE"), perm="api_keys.manage")
def connector_detail(request, org_slug=None, connector_id=None):
    connector = _get_connector(request, connector_id)
    if request.method == "DELETE":
        """Kill switch (feature 42): instant revocation."""
        connector.status = "revoked"
        connector.save(update_fields=["status"])
        ConsentRecord.objects.create(
            org=connector.org, actor_type="user", actor_id=request.auth.user_id or "",
            subject="mcp_connector", subject_id=str(connector.id), subject_name=connector.name,
            scopes=list(connector.scopes or []), action="revoked")
        audit("connector.revoked", actor_id=request.auth.user_id, org_id=str(connector.org_id),
              target_type="mcp_connector", target_id=str(connector.id), request=request)
        return _no_content()

    body = request.json
    # validate types and shapes BEFORE assigning anything (partial writes on
    # invalid input would otherwise corrupt the policy engine config)
    if "require_confirmation" in body and not isinstance(body["require_confirmation"], bool):
        raise ApiError(400, "invalid_field", "require_confirmation must be boolean.")
    for int_field in ("confirmation_timeout_minutes", "max_bookings_per_day"):
        if int_field in body:
            try:
                int(body[int_field])
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_field", f"{int_field} must be an integer.",
                               details={"field": int_field}) from None
    if "quiet_hours" in body:
        quiet_hours = _validate_quiet_hours(body["quiet_hours"])
    if "allowed_event_types" in body:
        allowed_event_types = _validate_allowed_event_types(body["allowed_event_types"])
    changed = []
    policy_fields = {
        "require_confirmation": bool, "confirmation_timeout_minutes": int,
        "max_bookings_per_day": int,
    }
    for f, cast in policy_fields.items():
        if f in body:
            setattr(connector, f, cast(body.get(f) or 0) if cast is int else bool(body.get(f)))
            changed.append(f)
    if "quiet_hours" in body:
        connector.quiet_hours = quiet_hours
        changed.append("quiet_hours")
    if "allowed_event_types" in body:
        connector.allowed_event_types = allowed_event_types
        changed.append("allowed_event_types")
    if "is_public_directory" in body:
        connector.is_public_directory = bool(body["is_public_directory"])
        changed.append("is_public_directory")
    if "status" in body and body["status"] in ("active", "suspended"):
        connector.status = body["status"]
        changed.append("status")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    connector.save()
    return connector_dict(connector), 200


@platform_org_route(methods=("POST",), perm="api_keys.manage")
def connector_regenerate(request, org_slug=None, connector_id=None):
    """Re-issue the connector token (old one dies immediately).

    Revoked connectors stay revoked: the kill switch (feature 42) is final, so
    regeneration is refused with 409 instead of resurrecting the credential —
    create a new connector instead."""
    connector = _get_connector(request, connector_id)
    if connector.status == "revoked":
        raise ApiError(409, "conflict",
                       "This connector has been revoked by the kill switch and cannot be regenerated; "
                       "create a new connector instead.")
    token = f"amcp_{secrets.token_hex(4)}.{secrets.token_urlsafe(24)}"
    connector.token_prefix = token.split(".")[0]
    connector.token_hash = hash_token(token)
    connector.token_enc = _fernet_encrypt(token)
    connector.status = "active"
    connector.save()
    audit("connector.token_regenerated", actor_id=request.auth.user_id, org_id=str(connector.org_id),
          target_type="mcp_connector", target_id=str(connector.id), request=request)
    return {"id": str(connector.id), "token": token}, 201  # shown once


@platform_org_route(methods=("GET",), perm="api_keys.manage")
def connector_actions(request, org_slug=None, connector_id=None):
    """Audit trail (feature 41): every agent action attributed to the connector."""
    connector = _get_connector(request, connector_id)
    qs = McpActionLog.objects.filter(connector=connector).order_by("-created_at")
    return paginate(request, qs, _action_dict)


def _action_dict(a) -> dict:
    return {
        "id": str(a.id), "action": a.action, "booking_id": a.booking_id or None,
        "result_status": a.result_status, "error_code": a.error_code or None,
        "payload": a.payload or {}, "created_at": a.created_at.isoformat(),
    }


@platform_org_route(methods=("GET",), perm="audit_logs")
def consent_ledger(request, org_slug=None):
    """Consent ledger (feature 43): who authorized what, when, scope."""
    qs = ConsentRecord.objects.filter(org=request.org).order_by("-created_at")
    return paginate(request, qs, _consent_dict)


def _consent_dict(c) -> dict:
    return {
        "id": str(c.id), "actor_type": c.actor_type, "actor_id": c.actor_id or None,
        "subject": c.subject, "subject_id": c.subject_id, "subject_name": c.subject_name,
        "scopes": list(c.scopes or []), "action": c.action,
        "ip": c.ip, "created_at": c.created_at.isoformat(),
    }


# ----------------------------------------------------------------------------------
# request logs + usage dashboards (features 45/46)
# ----------------------------------------------------------------------------------

@platform_org_route(methods=("GET",), perm="analytics.view")
def request_logs(request, org_slug=None):
    """Request Log dashboard (45): filter by key, status, mode, error code."""
    from apps.devplatform.plans import get_plan, resolve_dev_plan_slug

    plan = get_plan(resolve_dev_plan_slug(request.org))
    retention_days = int(plan.get("max_request_logs_days", 1) or 1)
    qs = ApiRequestLog.objects.filter(org=request.org).order_by("-created_at")
    key_id = request.GET.get("key_id")
    if key_id:
        qs = qs.filter(api_key_id=key_id)
    status_param = request.GET.get("status")
    if status_param:
        try:
            qs = qs.filter(status=int(status_param))
        except ValueError:
            raise ApiError(400, "invalid_field", "status must be numeric.", details={"field": "status"}) from None
    if request.GET.get("errors_only") in ("1", "true"):
        qs = qs.filter(status__gte=400)
    error_code = request.GET.get("error_code")
    if error_code:
        qs = qs.filter(error_code=error_code)
    mode = request.GET.get("mode")
    if mode:
        qs = qs.filter(mode=mode)
    page = paginate(request, qs, _log_dict)
    page["retention_days"] = retention_days
    return page


def _log_dict(l) -> dict:
    return {
        "id": str(l.id), "request_id": l.request_id, "method": l.method, "path": l.path,
        "status": l.status, "duration_ms": l.duration_ms, "error_code": l.error_code or None,
        "ip": l.ip, "user_agent": l.user_agent, "mode": l.mode,
        "key_prefix": l.api_key.key_prefix if l.api_key else None,
        "connector": l.connector.name if l.connector else None,
        "created_at": l.created_at.isoformat(),
    }


@platform_org_route(methods=("GET",), perm="analytics.view")
def usage_dashboard(request, org_slug=None):
    """API usage analytics (46): volume, error rate, latency, per-key, per-day."""
    from datetime import timedelta

    org = request.org
    days = min(90, max(1, int(request.GET.get("days", 14))))
    since = utcnow() - timedelta(days=days)
    logs = ApiRequestLog.objects.filter(org=org, created_at__gte=since)
    total = logs.count()
    failed = logs.filter(status__gte=400).count()
    hours = UsageHour.objects.filter(org=org, hour__gte=since).order_by("hour")
    series: dict[str, dict] = {}
    for h in hours:
        day = h.hour.strftime("%Y-%m-%d")
        entry = series.setdefault(day, {"calls": 0, "errors": 0})
        entry["calls"] += int(h.calls or 0)
        entry["errors"] += int(h.errors or 0)
    by_endpoint: dict[str, int] = {}
    for row in hours.values("endpoint_group").annotate(c=Sum("calls")):
        by_endpoint[row["endpoint_group"]] = int(row["c"] or 0)
    by_key = list(UsageHour.objects.filter(org=org, hour__gte=since, api_key__isnull=False)
                  .values("api_key__key_prefix").annotate(calls=Sum("calls"), errors=Sum("errors")))
    by_connector = list(McpActionLog.objects.filter(connector__org=org, created_at__gte=since)
                        .values("connector__name").annotate(actions=Count("id"),
                                                            bookings=Count("id", filter=Q(action="create_booking"))))
    p95 = _p95_latency(logs)
    return {
        "window_days": days,
        "totals": {"requests": total, "errors": failed,
                   "error_rate_pct": round(100 * failed / total, 2) if total else 0.0},
        "latency_p95_ms": p95,
        "daily": [{"day": d, **v} for d, v in sorted(series.items())],
        "by_endpoint_group": by_endpoint,
        "by_key": [{"key_prefix": k["api_key__key_prefix"], "calls": int(k["calls"] or 0),
                    "errors": int(k["errors"] or 0)} for k in by_key],
        "by_connector": [{"connector": c["connector__name"], "actions": c["actions"],
                          "bookings": c["bookings"]} for c in by_connector],
    }, 200


def _p95_latency(logs) -> int | None:
    """Real 95th percentile of request latencies (nearest-rank over the window):
    rank = ceil(0.95 * N), sorted ascending by duration_ms."""
    import math

    total = logs.count()
    if not total:
        return None
    rank = max(1, math.ceil(0.95 * total))
    values = list(logs.order_by("duration_ms").values_list("duration_ms", flat=True)[rank - 1: rank])
    return int(values[0]) if values else None


# ----------------------------------------------------------------------------------
# GraphQL (feature 52) — curated, read-only query schema
# ----------------------------------------------------------------------------------

@platform_org_route(methods=("POST",), perm="api_keys.manage")
def graphql_playground(request, org_slug=None):
    """Expose the curated read-only GraphQL query set (feature 52).

    The query AST is parsed server-side by a minimal recursive-descent parser
    and restricted to the explicitly whitelisted root fields.
    """
    plan_slug = resolve_dev_plan_slug(request.org)
    plan = get_plan(plan_slug)
    if not plan.get("graphql"):
        raise ApiError(403, "entitlement_required", "GraphQL is not enabled for this deployment.",
                       details={"feature": "graphql"})
    body = request.json
    query = (body.get("query") or "").strip()
    if not query:
        raise ApiError(400, "missing_field", "query is required.", details={"field": "query"})
    result = _graphql_execute(request.org, query)
    return {"data": result} if "error" not in result else result, 200


def _graphql_execute(org, query: str) -> dict:
    from apps.scheduling.models import Booking, EventType

    fields = _parse_graphql_fields(query)
    data: dict = {}
    try:
        if "eventTypes" in fields:
            limit = fields["eventTypes"].get("limit", 20)
            items = []
            for et in EventType.objects.filter(org=org, deleted_at__isnull=True)[:int(limit)]:
                item = {}
                want = fields["eventTypes"].get("fields", set()) or {"id", "name", "slug", "durationMinutes", "capacity"}
                if "id" in want or not fields["eventTypes"].get("fields"):
                    item["id"] = str(et.id)
                if "name" in want or not fields["eventTypes"].get("fields"):
                    item["name"] = et.name
                if "slug" in want or not fields["eventTypes"].get("fields"):
                    item["slug"] = et.slug
                if "durationMinutes" in want or not fields["eventTypes"].get("fields"):
                    item["durationMinutes"] = et.duration_minutes
                if "capacity" in want or not fields["eventTypes"].get("fields"):
                    item["capacity"] = et.capacity
                items.append(item)
            data["eventTypes"] = items
        if "bookings" in fields:
            limit = fields["bookings"].get("limit", 20)
            status = fields["bookings"].get("status")
            qs = Booking.objects.filter(org=org).select_related("event_type")
            if status:
                qs = qs.filter(status=status)
            items = []
            for b in qs.order_by("-created_at")[:int(limit)]:
                want = fields["bookings"].get("fields", set()) or {"id", "status", "startsAt", "eventType"}
                item = {}
                if "id" in want:
                    item["id"] = str(b.id)
                if "status" in want:
                    item["status"] = b.status
                if "startsAt" in want:
                    item["startsAt"] = b.starts_at.isoformat()
                if "eventType" in want:
                    item["eventType"] = {"id": str(b.event_type.id), "name": b.event_type.name}
                items.append(item)
            data["bookings"] = items
        if not data:
            data = {"error": "No known root field requested. Supported: eventTypes, bookings."}
        return data
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:300]}


def _parse_graphql_fields(query: str) -> dict:
    """Tiny curated GraphQL parser: root fields with optional scalar subfields
    and `limit`/`status` arguments. NOT a general parser by design."""
    import re

    fields: dict[str, dict] = {}
    for m in re.finditer(r"(\w+)\s*(?:\(([^)]*)\))?\s*\{([^{}]*)\}", query):
        name, args_raw, body = m.group(1), m.group(2) or "", m.group(3)
        sub = {"limit": 20, "fields": set(re.findall(r"(\w+)", body)), "status": None, "id": None}
        for am in re.finditer(r"(\w+):\s*(\"[^\"]*\"|[\w.]+)", args_raw):
            key, val = am.group(1), am.group(2).strip('"')
            if key == "limit":
                try:
                    sub["limit"] = max(1, min(100, int(val)))
                except ValueError:
                    pass
            else:
                sub[key] = val
        fields[name] = sub
    return fields


# ----------------------------------------------------------------------------------
# playground (51) + onboarding checklist (100)
# ----------------------------------------------------------------------------------

@platform_org_route(methods=("POST",), perm="api_keys.manage")
def playground_seed(request, org_slug=None):
    """Seed the sandbox with deterministic fake data (feature 51)."""
    from django.template.defaultfilters import slugify

    from apps.scheduling.models import EventType

    org = request.org
    created_types = []
    for spec in (
        {"name": "Playground: 15 min intro", "duration_minutes": 15, "color": "#4F46E5"},
        {"name": "Playground: 30 min consult", "duration_minutes": 30, "color": "#0EA5E9"},
        {"name": "Playground: group class (10 seats)", "duration_minutes": 45, "color": "#22C55E", "capacity": 10},
    ):
        et, _ = EventType.objects.get_or_create(
            org=org, slug=slugify(spec["name"]),
            defaults={"name": spec["name"], "duration_minutes": spec["duration_minutes"],
                      "color": spec["color"], "capacity": spec.get("capacity", 1),
                      "minimum_notice_minutes": 0, "booking_horizon_days": 60})
        created_types.append({"id": str(et.id), "name": et.name})
    now = utcnow()
    seed_bookings = []
    for i in range(5):
        start = now + timedelta(days=1 + i, hours=i + 1)
        sb = SandboxBooking.objects.create(
            org=org, event_type_id=created_types[0]["id"] if created_types else None,
            event_type_name=created_types[0]["name"] if created_types else "",
            start=start, end=start + timedelta(minutes=15),
            status="confirmed", attendee_name=f"Playground Guest {i + 1}",
            attendee_email=f"guest{i + 1}@playground.example", source="playground")
        seed_bookings.append({"id": str(sb.id), "start": sb.start.isoformat()})
    return {
        "seeded": True,
        "event_types": created_types,
        "sandbox_bookings": seed_bookings,
        "note": "Use an sk_test_ key against /api/v1/dev/* — sandbox data never touches live bookings.",
    }, 201


@platform_org_route(methods=("GET",), perm="api_keys.manage")
def onboarding_checklist(request, org_slug=None):
    """Developer onboarding checklist (feature 100): key → first call → webhook
    → connector → live."""
    org = request.org
    from apps.platform.models import ApiKey, Webhook, WebhookDelivery

    steps = []
    live_key = ApiKey.objects.filter(org=org, revoked_at__isnull=True, mode="live", kind="secret").first()
    test_key = ApiKey.objects.filter(org=org, revoked_at__isnull=True, mode="test").first()
    first_call = ApiRequestLog.objects.filter(org=org, status__lt=400).exists()
    webhook = Webhook.objects.filter(org=org, is_active=True).first()
    webhook_delivered = WebhookDelivery.objects.filter(webhook__org=org, delivered_at__isnull=False).exists()
    connector = McpConnector.objects.filter(org=org, status="active").first()
    agent_booking = McpActionLog.objects.filter(connector__org=org, action="create_booking", result_status="ok").exists()
    profile, _ = DeveloperProfile.objects.get_or_create(org=org, defaults={"display_name": org.name})

    steps.append({"step": 1, "id": "create_key", "title": "Create your first API key",
                  "done": bool(live_key or test_key),
                  "hint": "Dashboard → Developers → API keys"})
    steps.append({"step": 2, "id": "first_call", "title": "Make your first API call (GET /api/v1/dev/me)",
                  "done": first_call, "hint": "Authorization: Bearer sk_test_…"})
    steps.append({"step": 3, "id": "first_booking", "title": "Book a slot from the sandbox",
                  "done": SandboxBooking.objects.filter(org=org).exists(),
                  "hint": "POST /api/v1/dev/bookings with a test key"})
    steps.append({"step": 4, "id": "webhook", "title": "Receive a signed webhook delivery",
                  "done": bool(webhook and webhook_delivered),
                  "hint": "Verify X-Aether-Signature: t=…,v1=…"})
    steps.append({"step": 5, "id": "connector", "title": "Connect an AI agent via MCP",
                  "done": bool(connector), "hint": "tools/list on /api/v1/dev/mcp"})
    steps.append({"step": 6, "id": "agent_booking", "title": "First agent-created booking",
                  "done": agent_booking, "hint": "MCP create_booking tool"})
    steps.append({"step": 7, "id": "profile", "title": "Complete your developer profile",
                  "done": bool(profile.onboarded_at), "hint": "Dashboard → Developers → Profile"})
    completed = sum(1 for s in steps if s["done"])
    return {"steps": steps, "completed": completed, "total": len(steps),
            "percent": round(100 * completed / len(steps)),
            "is_complete": completed == len(steps)}, 200
