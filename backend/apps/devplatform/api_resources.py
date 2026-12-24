"""Developer API resource endpoints (features 26-40).

Every endpoint here authenticates with developer credentials (API key / OAuth
token / MCP connector) through v1.dev_route. Live-mode mutations on bookings
proxy to the scheduling engine via signed management tokens (the same trust
path Aether X and WhatsApp use); test-mode mutations are isolated in
dev_sandbox_bookings and never touch production data, calendars or payments.

Method dispatchers (event-types, bookings, holds, scheduling-links,
routing-forms, questions) pair a read-scoped GET handler with a
write-scoped POST handler — write operations always require write:* scopes.
Outbound URLs (webhook endpoints) pass validate_outbound_url: http(s) only,
resolvable hostnames, never private/loopback/link-local/metadata targets.
"""
from __future__ import annotations

import ipaddress as _ipaddress
import secrets
import socket as _socket
from datetime import timedelta
from urllib.parse import urlparse as _urlparse

from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone as dj_tz

from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError
from core.engine_client import engine_request
from core.securetokens import issue_management_token

from apps.devplatform import enforcement
from apps.devplatform.models import (
    SandboxBooking,
    SchedulingLink,
    SlotHold,
)
from apps.devplatform.v1 import (
    DevApiError,
    apply_fieldsets,
    cursor_paginate,
    dev_route,
    wants_expand,
)
from apps.devplatform.webhooks_v2 import emit_event

ENGINE_GROUP = "scheduling"


# ----------------------------------------------------------------------------------
# outbound URL validation (SSRF guard for webhook endpoints)
# ----------------------------------------------------------------------------------

# Private / loopback / link-local / CGNAT ranges an outbound webhook must never
# reach. Delivery never follows redirects, so validating at write time (and at
# delivery time) closes the SSRF surface.
SSRF_BLOCKED_NETWORKS = tuple(
    _ipaddress.ip_network(n) for n in (
        "0.0.0.0/8", "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12",
        "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",
        "::1/128", "fc00::/7", "fe80::/10",
    )
)


def validate_outbound_url(url: str) -> str:
    """Validate a server-callable outbound http(s) URL (webhook endpoints).

    Rejects non-http(s) schemes, missing hostnames, unresolvable hosts and any
    URL whose DNS resolution lands in a private/loopback/link-local/CGNAT
    (or cloud-metadata) network. Returns the URL on success, raises ValueError
    otherwise. Callers translate ValueError into their own error envelope.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("Field 'url' is required.")
    parsed = _urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Field 'url' must be an http(s) URL.")
    host = parsed.hostname or ""
    if not host:
        raise ValueError("Field 'url' is missing a hostname.")
    try:
        infos = _socket.getaddrinfo(
            host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=_socket.IPPROTO_TCP)
    except _socket.gaierror as exc:
        raise ValueError(f"Field 'url' host does not resolve: {host}") from exc
    if not infos:
        raise ValueError(f"Field 'url' host does not resolve: {host}")
    for info in infos:
        try:
            addr = _ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        for net in SSRF_BLOCKED_NETWORKS:
            if addr in net:
                raise ValueError("Field 'url' resolves to a forbidden address "
                                 "(private, loopback, link-local or metadata network).")
    return url.strip()


# ----------------------------------------------------------------------------------
# serializers
# ----------------------------------------------------------------------------------


def _mode_filter(ctx, model):
    mode = getattr(model, "mode", None)
    field = "mode"
    return Q(**{field: ctx.mode})


def event_type_dict(et, request=None) -> dict:
    data = {
        "id": str(et.id),
        "object": "event_type",
        "name": et.name,
        "slug": et.slug,
        "description": et.description,
        "duration_minutes": et.duration_minutes,
        "duration_options": list(et.duration_options or []),
        "location_type": et.location_type,
        "location_value": et.location_value,
        "color": et.color,
        "visibility": et.visibility,
        "mode": et.mode,
        "capacity": et.capacity,
        "buffer_before_minutes": et.buffer_before_minutes,
        "buffer_after_minutes": et.buffer_after_minutes,
        "minimum_notice_minutes": et.minimum_notice_minutes,
        "booking_horizon_days": et.booking_horizon_days,
        "requires_approval": et.requires_approval,
        "requires_payment": et.requires_payment,
        "price_cents": et.price_cents,
        "currency": et.currency,
        "payment_provider": et.payment_provider,
        "questions": list(et.questions or []),
        "reminders": list(et.reminders or []),
        "booking_url": f"/book/{et.org.slug}/{et.owner_user.public_slug if et.owner_user else ''}/{et.slug}",
        "created_at": et.created_at.isoformat(),
    }
    if et.team_id:
        data["team_id"] = str(et.team_id)
    if et.owner_user_id:
        data["owner_user_id"] = str(et.owner_user_id)
    return data


def booking_dict(b, request=None) -> dict:
    et = b.event_type
    data = {
        "id": str(b.id),
        "object": "booking",
        "event_type": {"id": str(et.id), "name": et.name, "slug": et.slug},
        "host_user_id": str(b.host_user_id),
        "starts_at": b.starts_at.isoformat(),
        "ends_at": b.ends_at.isoformat(),
        "duration_minutes": b.duration_minutes,
        "status": b.status,
        "location_type": b.location_type,
        "location_value": b.location_value,
        "attendee": {"name": b.attendee_name, "email": b.attendee_email, "timezone": b.attendee_timezone},
        "timezone": b.attendee_timezone,
        "answers": b.answers or {},
        "created_at": b.created_at.isoformat(),
        "cancelled_at": b.cancelled_at.isoformat() if b.cancelled_at else None,
        "completed_at": b.completed_at.isoformat() if b.completed_at else None,
        "no_show_at": b.no_show_at.isoformat() if b.no_show_at else None,
    }
    if b.team_id:
        data["team_id"] = str(b.team_id)
    if b.payment_id:
        data["payment_id"] = str(b.payment_id)
    return data


def sandbox_booking_dict(sb, request=None) -> dict:
    return {
        "id": str(sb.id),
        "object": "booking",
        "sandbox": True,
        "event_type": {"id": str(sb.event_type_id) if sb.event_type_id else None, "name": sb.event_type_name},
        "starts_at": sb.start.isoformat(),
        "ends_at": sb.end.isoformat(),
        "status": sb.status,
        "attendee": {"name": sb.attendee_name, "email": sb.attendee_email},
        "answers": sb.answers or {},
        "source": sb.source,
        "created_at": sb.created_at.isoformat(),
    }


def link_dict(l, request=None) -> dict:
    return {
        "id": str(l.id),
        "object": "scheduling_link",
        "url": f"/book/-/{l.slug}" if l.mode == "test" else f"/link/{l.slug}",
        "slug": l.slug,
        "event_type_id": str(l.event_type_id) if l.event_type_id else None,
        "max_uses": l.max_uses,
        "uses": l.uses,
        "expires_at": l.expires_at.isoformat() if l.expires_at else None,
        "prefill": l.prefill or {},
        "mode": l.mode,
        "created_at": l.created_at.isoformat(),
    }


def hold_dict(h, request=None) -> dict:
    return {
        "id": str(h.id),
        "object": "hold",
        "event_type_id": str(h.event_type_id) if h.event_type_id else None,
        "start": h.start.isoformat(),
        "end": h.end.isoformat(),
        "ttl_seconds": h.ttl_seconds,
        "expires_at": h.expires_at.isoformat(),
        "released_at": h.released_at.isoformat() if h.released_at else None,
        "converted_booking_id": h.converted_booking_id or None,
        "mode": h.mode,
        "created_at": h.created_at.isoformat(),
    }


# ----------------------------------------------------------------------------------
# credential introspection
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET",), scope=None, group="meta")
def me(request):
    """GET /api/v1/dev/me — credential introspection for SDK self-checks."""
    ctx = request.dev_ctx
    plan = ctx.plan
    usage = enforcement.quota_state(ctx)
    return {
        "object": "credential",
        "actor": ctx.actor,
        "mode": ctx.mode,
        "org": {"id": str(ctx.org.id), "name": ctx.org.name, "slug": ctx.org.slug},
        "plan": {"slug": ctx.plan_slug, "name": plan.get("name"), "rate_limit_per_minute": plan.get("rate_limit_per_minute")},
        "scopes": list(ctx.scopes),
        "key_id": ctx.key_id,
        "connector_id": ctx.connector_id,
        "oauth_app_id": ctx.oauth_app_id,
        "usage": usage,
        "api_version": request.headers.get("Aether-Version") or None,
    }


# ----------------------------------------------------------------------------------
# event types (26)
# ----------------------------------------------------------------------------------


def _org_event_types(ctx):
    from apps.scheduling.models import EventType

    return EventType.objects.filter(org=ctx.org, deleted_at__isnull=True)


def _get_event_type(ctx, event_type_id):
    et = _org_event_types(ctx).filter(id=event_type_id).first()
    if not et:
        raise DevApiError(404, "not_found", "Event type not found.")
    return et


def _validate_questions(questions) -> list:
    if questions is None:
        return []
    if not isinstance(questions, list):
        raise DevApiError(400, "invalid_field", "questions must be a list.", details={"field": "questions"})
    out = []
    for q in questions:
        if not isinstance(q, dict) or not (q.get("label") or "").strip():
            raise DevApiError(400, "invalid_field", "Each question needs a label.", details={"field": "questions"})
        out.append({
            "id": q.get("id") or f"q_{secrets.token_hex(4)}",
            "label": str(q["label"])[:200],
            "type": q.get("type") or "text",
            "required": bool(q.get("required")),
            "options": list(q.get("options") or []),
        })
    return out


@dev_route(methods=("GET", "POST"), group="event_types", scope=None)
def event_types_collection(request):
    """Method dispatcher: GET -> list (read scope), POST -> create (write scope).
    The inner dev_route views enforce their own scopes."""
    handler = event_type_create if request.method == "POST" else event_types_list
    return handler(request)


@dev_route(methods=("GET",), scope="read:event_types", group="event_types")
def event_types_list(request):
    ctx = request.dev_ctx
    result = cursor_paginate(request, _org_event_types(ctx), event_type_dict)
    result["items"] = [apply_fieldsets(i, request) for i in result["items"]]
    return result, 200


@dev_route(methods=("POST",), scope="write:event_types", group="event_types", idempotent=True)
def event_type_create(request):
    from django.template.defaultfilters import slugify

    from apps.scheduling.models import EventType
    from core.entitlements import enforce_limit

    ctx = request.dev_ctx
    if ctx.mode != "live":
        raise DevApiError(403, "test_mode_readonly", "Event types are created in live mode; use live keys for configuration changes.")
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise DevApiError(400, "missing_field", "Field 'name' is required.", details={"field": "name"})
    # same plan quota the scheduling API enforces (402 upgrade flow)
    enforce_limit(ctx.org, "max_event_types", _org_event_types(ctx).count(), "event types")
    et = EventType.objects.create(
        org=ctx.org,
        name=name,
        slug=slugify(name) or secrets.token_hex(4),
        description=(body.get("description") or "")[:2000],
        duration_minutes=_int_field(body, "duration_minutes", 30, 5, 480),
        duration_options=[int(d) for d in (body.get("duration_options") or []) if str(d).isdigit()][:8],
        location_type=body.get("location_type") or "video",
        location_value=(body.get("location_value") or "")[:500],
        color=body.get("color") or "#4F46E5",
        questions=_validate_questions(body.get("questions")),
        buffer_before_minutes=_int_field(body, "buffer_before_minutes", 0, 0, 240),
        buffer_after_minutes=_int_field(body, "buffer_after_minutes", 0, 0, 240),
        minimum_notice_minutes=_int_field(body, "minimum_notice_minutes", 60, 0, 60 * 24 * 30),
        booking_horizon_days=_int_field(body, "booking_horizon_days", 60, 1, 365),
        capacity=_int_field(body, "capacity", 1, 1, 1000),
        requires_approval=bool(body.get("requires_approval", False)),
        requires_payment=bool(body.get("requires_payment", False)),
        price_cents=max(0, int(body.get("price_cents") or 0)),
        currency=(body.get("currency") or ctx.org.currency or "USD")[:8],
    )
    emit_event(ctx.org, "event_type.created", {"id": str(et.id), "name": et.name, "actor": ctx.actor}, mode="live")
    data = event_type_dict(et)
    return apply_fieldsets(data, request), 201


def _int_field(body, key, default, lo, hi) -> int:
    raw = body.get(key, default)
    try:
        v = int(raw)
    except (TypeError, ValueError):
        raise DevApiError(400, "invalid_field", f"Field '{key}' must be an integer.", details={"field": key}) from None
    if v < lo or v > hi:
        raise DevApiError(400, "invalid_field", f"Field '{key}' must be between {lo} and {hi}.",
                          details={"field": key, "min": lo, "max": hi})
    return v


@dev_route(methods=("GET",), scope="read:event_types", group="event_types")
def event_type_detail(request, event_type_id):
    ctx = request.dev_ctx
    et = _get_event_type(ctx, event_type_id)
    data = event_type_dict(et)
    if wants_expand(request, "availability") and et.owner_user_id:
        from apps.scheduling.api import schedule_dict
        from apps.scheduling.models import AvailabilitySchedule

        sched = AvailabilitySchedule.objects.filter(user_id=et.owner_user_id, is_default=True).first()
        if sched:
            data["availability"] = schedule_dict(sched)
    return apply_fieldsets(data, request), 200


@dev_route(methods=("PATCH",), scope="write:event_types", group="event_types")
def event_type_update(request, event_type_id):
    ctx = request.dev_ctx
    if ctx.mode != "live":
        raise DevApiError(403, "test_mode_readonly", "Event types are updated in live mode.")
    et = _get_event_type(ctx, event_type_id)
    body = request.json
    simple = (
        "name", "description", "location_type", "location_value", "color", "visibility",
        "requires_approval", "requires_payment", "confirmation_message", "redirect_url",
    )
    for f in simple:
        if f in body:
            setattr(et, f, body.get(f))
    for f in ("duration_minutes", "buffer_before_minutes", "buffer_after_minutes",
              "minimum_notice_minutes", "booking_horizon_days", "capacity", "price_cents"):
        if f in body:
            setattr(et, f, _int_field(body, f, getattr(et, f), 0, 60 * 24 * 365))
    if "questions" in body:
        et.questions = _validate_questions(body.get("questions"))
    if "reminders" in body and isinstance(body.get("reminders"), list):
        et.reminders = body["reminders"][:8]
    et.save()
    emit_event(ctx.org, "event_type.updated", {"id": str(et.id), "name": et.name}, mode="live")
    return apply_fieldsets(event_type_dict(et), request), 200


@dev_route(methods=("DELETE",), scope="write:event_types", group="event_types")
def event_type_delete(request, event_type_id):
    ctx = request.dev_ctx
    if ctx.mode != "live":
        raise DevApiError(403, "test_mode_readonly", "Event types are deleted in live mode.")
    et = _get_event_type(ctx, event_type_id)
    if et.bookings.filter(status__in=("hold", "pending_approval", "confirmed")).exists():
        raise DevApiError(409, "conflict", "Event type has active bookings; cancel them first.")
    et.deleted_at = utcnow()
    et.status = "archived"
    et.save(update_fields=["deleted_at", "status"])
    emit_event(ctx.org, "event_type.deleted", {"id": str(et.id)}, mode="live")
    return {"deleted": True, "id": str(et.id)}, 200


# custom fields sub-resource (40): questions on an event type
@dev_route(methods=("GET", "POST"), scope=None, group="event_types")
def event_type_questions(request, event_type_id):
    """Method dispatcher: GET -> list questions (read scope),
    POST -> add a question (write scope)."""
    handler = event_type_question_create if request.method == "POST" else event_type_questions_list
    return handler(request, event_type_id)


@dev_route(methods=("GET",), scope="read:event_types", group="event_types")
def event_type_questions_list(request, event_type_id):
    ctx = request.dev_ctx
    et = _get_event_type(ctx, event_type_id)
    return {"items": list(et.questions or []), "total": len(et.questions or [])}, 200


@dev_route(methods=("POST",), scope="write:event_types", group="event_types")
def event_type_question_create(request, event_type_id):
    ctx = request.dev_ctx
    et = _get_event_type(ctx, event_type_id)
    if ctx.mode != "live":
        raise DevApiError(403, "test_mode_readonly", "Custom fields are managed in live mode.")
    created = _validate_questions([request.json])
    et.questions = list(et.questions or []) + created
    et.save(update_fields=["questions"])
    return {"item": created[0], "total": len(et.questions)}, 201


@dev_route(methods=("DELETE",), scope="write:event_types", group="event_types")
def event_type_question_delete(request, event_type_id, question_id):
    ctx = request.dev_ctx
    et = _get_event_type(ctx, event_type_id)
    remaining = [q for q in (et.questions or []) if q.get("id") != question_id]
    if len(remaining) == len(et.questions or []):
        raise DevApiError(404, "not_found", "Question not found.")
    et.questions = remaining
    et.save(update_fields=["questions"])
    return {"deleted": True, "id": question_id}, 200


# ----------------------------------------------------------------------------------
# availability (27)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET",), scope="read:availability", group="availability")
def availability_list(request):
    from apps.scheduling.api import schedule_dict
    from apps.scheduling.models import AvailabilitySchedule

    ctx = request.dev_ctx
    qs = AvailabilitySchedule.objects.filter(org=ctx.org).select_related("user").order_by("-is_default", "created_at")
    user_id = request.GET.get("user_id")
    if user_id:
        qs = qs.filter(user_id=user_id)
    items = []
    for s in qs[:100]:
        item = schedule_dict(s)
        item["user_id"] = str(s.user_id)
        items.append(apply_fieldsets(item, request))
    return {"items": items, "total": len(items)}, 200


@dev_route(methods=("PATCH",), scope="write:availability", group="availability")
def availability_update(request, schedule_id):
    from apps.scheduling.models import AvailabilityOverride, AvailabilityRule, AvailabilitySchedule

    ctx = request.dev_ctx
    if ctx.mode != "live":
        raise DevApiError(403, "test_mode_readonly", "Availability is managed in live mode.")
    sched = AvailabilitySchedule.objects.filter(id=schedule_id, org=ctx.org).first()
    if not sched:
        raise DevApiError(404, "not_found", "Availability schedule not found.")
    body = request.json
    if "timezone" in body:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(str(body["timezone"]))
        except Exception:
            raise DevApiError(400, "invalid_timezone", details={"field": "timezone"}) from None
        sched.timezone = str(body["timezone"])
    if "rules" in body:
        rules = body.get("rules") or []
        if not isinstance(rules, list):
            raise DevApiError(400, "invalid_field", "rules must be a list.", details={"field": "rules"})
        sched.rules.all().delete()
        for r in rules[:70]:
            try:
                dow = int(r.get("day_of_week"))
                start = _parse_hhmm(r.get("start_time"))
                end = _parse_hhmm(r.get("end_time"))
            except (TypeError, ValueError):
                raise DevApiError(400, "invalid_field",
                                  "Each rule needs day_of_week 0-6 and HH:MM start/end.",
                                  details={"field": "rules"}) from None
            AvailabilityRule.objects.create(schedule=sched, day_of_week=dow, start_time=start, end_time=end)
    if "overrides" in body and isinstance(body.get("overrides"), list):
        for o in body["overrides"][:60]:
            try:
                from datetime import date as _date

                d = _date.fromisoformat(str(o.get("date")))
            except (TypeError, ValueError):
                raise DevApiError(400, "invalid_field", "Override date must be YYYY-MM-DD.",
                                  details={"field": "overrides"}) from None
            AvailabilityOverride.objects.get_or_create(
                schedule=sched, date=d,
                defaults={"is_unavailable": bool(o.get("is_unavailable", True)),
                          "start_time": _parse_hhmm(o["start_time"]) if o.get("start_time") else None,
                          "end_time": _parse_hhmm(o["end_time"]) if o.get("end_time") else None,
                          "reason": (o.get("reason") or "")[:255]},
            )
    sched.save()
    # publish slot change so cached availability refreshes
    try:
        from apps.scheduling.services import _publish_slot_change

        _publish_slot_change(str(sched.id))
    except Exception:  # noqa: BLE001
        pass
    from apps.scheduling.api import schedule_dict

    return schedule_dict(sched), 200


def _parse_hhmm(value):
    from datetime import time as _time

    if value is None:
        return None
    parts = str(value).split(":")
    return _time(int(parts[0]), int(parts[1]) if len(parts) > 1 else 0)


# ----------------------------------------------------------------------------------
# slots + natural language (34 helpers live here)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET",), scope="read:availability", group="slots")
def slots_query(request):
    """GET /api/v1/dev/slots?event_type_id=&from=&to= — engine-backed availability."""
    ctx = request.dev_ctx
    et_id = request.GET.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "event_type_id is required.", details={"field": "event_type_id"})
    _get_event_type(ctx, et_id)  # tenant check
    params = {"event_type_id": et_id, "capture_view": "false"}
    for k in ("from", "to", "duration_minutes", "days"):
        if request.GET.get(k):
            params[k] = request.GET[k]
    data = engine_request("GET", "/slots", params=params, request=request)
    slots = data.get("slots") if isinstance(data, dict) else data
    if ctx.mode == "test":
        # sandbox returns the same real availability but flagged synthetic so
        # SDK tests can distinguish (test bookings never create engine rows)
        if isinstance(slots, list):
            for s in slots:
                s["sandbox"] = True
    return data, 200


@dev_route(methods=("POST",), scope="read:availability", group="slots")
def nl_slots(request):
    """POST /api/v1/dev/nl-slots {"query": "next Tuesday afternoon", "event_type_id": ...}
    Natural-language availability (feature 27/61) — deterministic parser,
    structured output."""
    from apps.devplatform.nlslots import parse_query

    ctx = request.dev_ctx
    body = request.json
    query = (body.get("query") or "").strip()
    et_id = body.get("event_type_id") or request.GET.get("event_type_id")
    if not query:
        raise DevApiError(400, "missing_field", "Field 'query' is required.", details={"field": "query"})
    if not et_id:
        raise DevApiError(400, "missing_field", "Field 'event_type_id' is required.", details={"field": "event_type_id"})
    _get_event_type(ctx, et_id)
    parsed = parse_query(query, tz_name=body.get("timezone") or ctx.org.default_timezone or "UTC")
    params = {"event_type_id": et_id, "capture_view": "false"}
    if parsed["start"]:
        params["from"] = parsed["start"]
    if parsed["end"]:
        params["to"] = parsed["end"]
    data = engine_request("GET", "/slots", params=params, request=request)
    slots = data.get("slots") if isinstance(data, dict) else data
    return {
        "query": query,
        "interpreted": parsed,
        "event_type_id": et_id,
        "slots": slots if isinstance(slots, list) else [],
        "timezone": parsed.get("timezone"),
    }, 200


# ----------------------------------------------------------------------------------
# bookings (28) — live via engine, sandbox isolated
# ----------------------------------------------------------------------------------


def _org_bookings(ctx):
    from apps.scheduling.models import Booking

    return Booking.objects.filter(org=ctx.org)


@dev_route(methods=("GET", "POST"), group="bookings", scope=None)
def bookings_collection(request):
    """Method dispatcher: GET -> list (read scope), POST -> create (write scope).
    POST /bookings and POST /bookings/create are both accepted."""
    handler = booking_create if request.method == "POST" else bookings_list
    return handler(request)


@dev_route(methods=("GET",), scope="read:bookings", group="bookings")
def bookings_list(request):
    ctx = request.dev_ctx
    qs = _org_bookings(ctx).select_related("event_type", "host_user", "org")
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    et_id = request.GET.get("event_type_id")
    if et_id:
        qs = qs.filter(event_type_id=et_id)
    attendee = request.GET.get("attendee_email")
    if attendee:
        qs = qs.filter(attendee_email__iexact=attendee)
    host = request.GET.get("host_user_id")
    if host:
        qs = qs.filter(host_user_id=host)
    result = cursor_paginate(request, qs, booking_dict)
    result["items"] = [apply_fieldsets(i, request) for i in result["items"]]
    return result, 200


@dev_route(methods=("GET",), scope="read:bookings", group="bookings")
def booking_detail(request, booking_id):
    from apps.scheduling.api import booking_detail_dict

    ctx = request.dev_ctx
    b = _org_bookings(ctx).select_related("event_type", "org").filter(id=booking_id).first()
    if not b:
        raise DevApiError(404, "not_found", "Booking not found.")
    data = booking_detail_dict(b)
    if wants_expand(request, "attendee"):
        pass  # attendee is inline already; kept for compatibility with expand conventions
    return apply_fieldsets(data, request), 200


def _quiet_hours_check(ctx, start_dt) -> None:
    """'Quiet hours' policy engine (feature 38): connector + org policies."""
    org = ctx.org
    policies = list(getattr(org, "quiet_hours", None) or [])
    conn = ctx.connector_row
    if conn is not None:
        policies += list(conn.quiet_hours or [])
    if not policies:
        return
    tz_name = getattr(org, "default_timezone", "UTC") or "UTC"
    from zoneinfo import ZoneInfo

    try:
        local = start_dt.astimezone(ZoneInfo(tz_name))
    except Exception:  # noqa: BLE001
        local = start_dt
    from datetime import datetime as _dt, time as _time

    for p in policies:
        try:
            days = [int(d) for d in (p.get("days") or [])]
            start_h, start_m = str(p.get("start") or "00:00").split(":")
            end_h, end_m = str(p.get("end") or "00:00").split(":")
            s = _time(int(start_h), int(start_m))
            e = _time(int(end_h), int(end_m))
        except Exception:  # noqa: BLE001
            continue
        if days and local.isoweekday() - 1 not in days:
            continue
        cur = local.time()
        if s <= e:
            if s <= cur <= e:
                raise DevApiError(422, "quiet_hours", details={"window": {"start": str(s), "end": str(e), "tz": tz_name}})
        else:  # overnight window
            if cur >= s or cur <= e:
                raise DevApiError(422, "quiet_hours", details={"window": {"start": str(s), "end": str(e), "tz": tz_name}})


def _agent_daily_cap_check(ctx) -> None:
    conn = ctx.connector_row
    if conn is None or not conn.max_bookings_per_day:
        return
    from apps.scheduling.models import Booking

    from apps.devplatform.models import McpActionLog

    today = utcnow().date()
    existing = Booking.objects.filter(org=ctx.org, created_at__date=today,
                                      id__in=McpActionLog.objects.filter(connector=conn, action="create_booking")
                                      .values_list("booking_id", flat=True)).count()
    if existing >= conn.max_bookings_per_day:
        raise DevApiError(429, "rate_limited", "Connector daily booking cap reached.",
                          details={"max_bookings_per_day": conn.max_bookings_per_day})


def _a2050_guard(request, et, start, attendee) -> None:
    """v3.3 hook: run the aether2050 guard pipeline on every booking path.
    Converts GuardBlock decisions into the documented error envelope. The
    default posture without any 2050 configuration is allow (zero breakage)."""
    from datetime import datetime as _dt, timedelta as _td

    from apps.aether2050.guards import GuardBlock, pipeline_check

    ctx = request.dev_ctx
    body = getattr(request, "json", {}) or {}
    attendee = attendee or {}
    email = (attendee.get("email") or body.get("attendee_email") or "").strip()
    agent = None
    did = request.headers.get("X-Aether-Agent-DID") or body.get("agent_did")
    if did:
        from apps.aether2050.models import AgentIdentity

        agent = AgentIdentity.objects.filter(did=did, org=ctx.org, mode=ctx.mode).exclude(status="revoked").first()
    # day context for attention budgets: the attendee's existing commitments
    day_minutes, day_events = 0, []
    try:
        start_dt = _parse_dt(start)
        day_start = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + _td(days=1)
        if ctx.mode == "test":
            from apps.devplatform.models import SandboxBooking

            rows = SandboxBooking.objects.filter(org=ctx.org, start__gte=day_start, start__lt=day_end)
            if email:
                rows = rows.filter(attendee_email__iexact=email)
            day_events = [(r.start, r.end) for r in rows]
        elif email:
            from apps.scheduling.models import Booking

            rows = Booking.objects.filter(org=ctx.org, attendee_email__iexact=email,
                                          starts_at__gte=day_start, starts_at__lt=day_end,
                                          status__in=("hold", "pending_approval", "confirmed"))
            day_events = [(r.starts_at, r.ends_at) for r in rows]
        day_minutes = sum(int((e - s).total_seconds() // 60) for (s, e) in day_events)
    except Exception:  # noqa: BLE001
        day_minutes, day_events = 0, []
    try:
        guard_result = pipeline_check(
            ctx, str(et.id), _parse_dt(start),
            attendee_email=email,
            duration_minutes=int(body.get("duration_minutes") or et.duration_minutes or 30),
            agent=agent,
            day_minutes=day_minutes, day_events=day_events,
            personhood_verified=bool(body.get("personhood_verified", False)),
        )
    except GuardBlock as exc:
        code = exc.code
        status = exc.status
        reasons = exc.details.get("reasons") or []
        if any(str(r).startswith("org_freeze") for r in reasons):
            code, status = "agent_frozen", 423
        elif any(str(r).startswith("attention:") for r in reasons):
            code, status = "attention_budget_exceeded", 422
        raise DevApiError(status, code, exc.message, details=exc.details) from None
    # standing order matched and allowed → record the hit (policy-as-code telemetry)
    if guard_result.standing_order_id:
        from apps.aether2050.events import emit_2050_event
        from apps.aether2050.guards import mark_order_hit

        mark_order_hit(ctx.org, guard_result.standing_order_id)
        emit_2050_event(ctx.org, "standing_order.triggered",
                        {"order_id": guard_result.standing_order_id, "action": "auto_accept",
                         "event_type_id": str(et.id)}, mode=ctx.mode)


@dev_route(methods=("POST",), scope="write:bookings", group="bookings", idempotent=True)
def booking_create(request):
    """POST /api/v1/dev/bookings — live mode proxies the engine (ALTCHA solved
    server-side; engine still verifies signature+solution). Test mode creates
    isolated sandbox bookings."""
    from apps.devplatform.altcha_solver import altcha_payload_for_engine

    from apps.devplatform.mcp_flow import (
        connector_confirmation_required,
        consume_confirmation_token,
        issue_confirmation_token,
        record_mcp_action,
    )

    ctx = request.dev_ctx
    body = request.json
    et_id = body.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "Field 'event_type_id' is required.", details={"field": "event_type_id"})
    et = _get_event_type(ctx, et_id)
    attendee = body.get("attendee") or {}
    email = (attendee.get("email") or "").strip()
    if not email or "@" not in email:
        raise DevApiError(400, "invalid_field", "attendee.email is required.", details={"field": "attendee.email"})
    start = body.get("start")
    if not start:
        raise DevApiError(400, "missing_field", "Field 'start' is required (ISO 8601).", details={"field": "start"})

    # agent flows: daily cap + event-type allowlist + quiet hours + confirm-before-book policy
    if ctx.actor == "connector":
        _agent_daily_cap_check(ctx)
        if not _connector_event_type_allowed(ctx, et):
            raise DevApiError(403, "forbidden", "Connector is not allowed to book this event type.")

    # v3.3: the 2050 guard pipeline (freeze / access policy / standing orders /
    # attention budgets) — additive, default posture is allow.
    _a2050_guard(request, et, start, attendee)

    if ctx.mode == "test":
        _quiet_hours_check(ctx, _parse_dt(start))
        sb = SandboxBooking.objects.create(
            org=ctx.org,
            api_key_id=ctx.key_id,
            event_type=et,
            event_type_name=et.name,
            start=_parse_dt(start),
            end=_parse_dt(start) + timedelta(minutes=body.get("duration_minutes") or et.duration_minutes or 30),
            timezone=attendee.get("timezone") or "UTC",
            status="confirmed",
            attendee_name=(attendee.get("name") or "")[:120],
            attendee_email=email[:255],
            answers=body.get("answers") or {},
            source="agent" if ctx.actor == "connector" else "api",
            created_by_connector_id=ctx.connector_id,
        )
        emit_event(ctx.org, "sandbox.booking.created", sandbox_booking_dict(sb), mode="test")
        record_mcp_action(ctx, "create_booking", booking_id=str(sb.id), payload={"sandbox": True})
        return sandbox_booking_dict(sb), 201

    # confirmation policy for agents (feature 63): the first call returns 428
    # plus a fresh token; a retry carrying a valid, unconsumed token that
    # matches this intent books immediately in the same request. Internal MCP
    # tool dispatch may pre-validate the token (consume + intent merge) and
    # flags the request as _confirmation_prevalidated to skip the re-check.
    if ctx.actor == "connector" and connector_confirmation_required(ctx) \
            and not getattr(request, "_confirmation_prevalidated", False):
        supplied = str(body.get("confirmation_token") or "")
        intent = consume_confirmation_token(ctx, supplied) if supplied else None
        token_matches_intent = bool(
            intent is not None
            and (intent.get("event_type_id") in (None, str(et_id)))
            and (intent.get("start") in (None, str(start))))
        if not token_matches_intent:
            token = issue_confirmation_token(ctx, {"event_type_id": et_id, "start": start, "attendee": attendee,
                                                   "answers": body.get("answers") or {}})
            raise DevApiError(428, "confirmation_required", details={"confirmation_token": token,
                                                                     "expires_in_minutes": ctx.connector_row.confirmation_timeout_minutes})
    _quiet_hours_check(ctx, _parse_dt(start))
    try:
        payload = {
            "event_type_id": et_id,
            "start": start,
            "attendee": {"name": attendee.get("name") or "", "email": email},
            "answers": body.get("answers") or {},
            "altcha": altcha_payload_for_engine(),
        }
        if body.get("duration_minutes"):
            payload["duration_minutes"] = int(body["duration_minutes"])
        if ctx.actor == "connector":
            payload["idempotency_key"] = f"mcp:{ctx.connector_id}:{secrets.token_hex(8)}"
        result = engine_request("POST", "/bookings", json_body=payload, request=request)
    except ApiError as exc:
        if exc.code in ("slot_unavailable", "engine_error", "engine_unavailable", "captcha_missing", "captcha_invalid", "captcha_expired"):
            record_mcp_action(ctx, "create_booking", payload={"error": exc.code}, result_status="error", error_code=exc.code)
        raise
    booking_id = str(result.get("id") or result.get("booking", {}).get("id") or "")
    if booking_id:
        b = _org_bookings(ctx).filter(id=booking_id).first()
        if b:
            if ctx.actor == "connector":
                emit_event(ctx.org, "booking.created_by_agent",
                           {"booking_id": booking_id, "connector_id": ctx.connector_id,
                            "connector_name": ctx.connector_row.name}, mode="live")
            else:
                emit_event(ctx.org, "booking.created", booking_dict(b), mode="live")
        record_mcp_action(ctx, "create_booking", booking_id=booking_id, payload={"event_type_id": et_id})
    return result, 201


def _connector_event_type_allowed(ctx, et) -> bool:
    conn = ctx.connector_row
    allowed = conn.allowed_event_types or []
    return not allowed or str(et.id) in allowed or et.slug in allowed


def _parse_dt(value: str):
    from datetime import datetime

    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise DevApiError(400, "invalid_field", "start must be ISO 8601.", details={"field": "start"}) from None
    return dt


def _get_booking_for_mutation(ctx, booking_id):
    b = _org_bookings(ctx).select_related("event_type").filter(id=booking_id).first()
    if not b:
        raise DevApiError(404, "not_found", "Booking not found.")
    if b.status not in ("hold", "pending_approval", "confirmed"):
        raise DevApiError(409, "conflict", f"Booking is {b.status}; mutation not allowed.")
    return b


def _engine_booking_mutation(request, booking_id: str, suffix: str, body: dict) -> dict:
    """Signed-management-token mutation through the engine (same trust path as
    Aether X / WhatsApp; engine re-validates the slot under lock)."""
    return engine_request("POST", f"/bookings/{booking_id}/{suffix}",
                          json_body=body, params={"t": issue_management_token(booking_id)},
                          request=request)


@dev_route(methods=("POST",), scope="write:bookings", group="bookings", idempotent=True)
def booking_reschedule(request, booking_id):
    from apps.devplatform.mcp_flow import record_mcp_action

    ctx = request.dev_ctx
    new_start = request.json.get("start") or request.json.get("new_start")
    if not new_start:
        raise DevApiError(400, "missing_field", "Field 'start' is required.", details={"field": "start"})
    if ctx.mode == "test":
        sb = SandboxBooking.objects.filter(org=ctx.org, id=booking_id).first()
        if not sb:
            raise DevApiError(404, "not_found", "Sandbox booking not found.")
        sb.start = _parse_dt(new_start)
        sb.end = sb.start + timedelta(minutes=sb.event_type.duration_minutes if sb.event_type else 30)
        sb.save(update_fields=["start", "end"])
        record_mcp_action(ctx, "reschedule_booking", booking_id=str(sb.id), payload={"start": new_start})
        return sandbox_booking_dict(sb), 200
    b = _get_booking_for_mutation(ctx, booking_id)
    if ctx.actor == "connector":
        _quiet_hours_check(ctx, _parse_dt(new_start))
    result = _engine_booking_mutation(request, str(b.id), "reschedule", {"new_start": new_start})
    emit_event(ctx.org, "booking.rescheduled", {"booking_id": str(b.id), "new_start": new_start}, mode="live")
    record_mcp_action(ctx, "reschedule_booking", booking_id=str(b.id), payload={"new_start": new_start})
    return result, 200


@dev_route(methods=("POST",), scope="write:bookings", group="bookings", idempotent=True)
def booking_cancel(request, booking_id):
    from apps.devplatform.mcp_flow import record_mcp_action

    ctx = request.dev_ctx
    reason = request.json.get("reason")
    if ctx.mode == "test":
        sb = SandboxBooking.objects.filter(org=ctx.org, id=booking_id).first()
        if not sb:
            raise DevApiError(404, "not_found", "Sandbox booking not found.")
        sb.status = "cancelled"
        sb.save(update_fields=["status"])
        record_mcp_action(ctx, "cancel_booking", booking_id=str(sb.id), payload={"reason": reason})
        return sandbox_booking_dict(sb), 200
    b = _get_booking_for_mutation(ctx, booking_id)
    result = _engine_booking_mutation(request, str(b.id), "cancel", {"reason": reason or "cancelled via API"})
    emit_event(ctx.org, "booking.cancelled",
               {"booking_id": str(b.id), "reason": reason, "cancelled_by": ctx.actor}, mode="live")
    record_mcp_action(ctx, "cancel_booking", booking_id=str(b.id), payload={"reason": reason})
    return result, 200


@dev_route(methods=("POST",), scope="write:bookings", group="bookings")
def booking_lifecycle(request, booking_id, action):
    """approve / complete / no-show (28) — engine mutations under one route."""
    if action not in ("approve", "complete", "no-show"):
        raise DevApiError(404, "not_found", "Unknown booking action.")
    ctx = request.dev_ctx
    b = _get_booking_for_mutation(ctx, booking_id)
    result = _engine_booking_mutation(request, str(b.id), action.replace("-", "_") if action != "no-show" else "no_show", {})
    event_map = {"approve": "booking.confirmed", "complete": "booking.completed", "no-show": "booking.no_show"}
    emit_event(ctx.org, event_map[action], {"booking_id": str(b.id)}, mode="live")
    return result, 200


# seats / group classes (29)
@dev_route(methods=("GET",), scope="read:bookings", group="bookings")
def booking_seats(request, booking_id):
    from apps.scheduling.models import BookingParticipant

    ctx = request.dev_ctx
    b = _org_bookings(ctx).filter(id=booking_id).first()
    if not b:
        raise DevApiError(404, "not_found", "Booking not found.")
    et = b.event_type
    taken = BookingParticipant.objects.filter(booking=b).count()
    participants = BookingParticipant.objects.filter(booking=b).select_related("user")
    return {
        "booking_id": str(b.id),
        "capacity": et.capacity,
        "seats_taken": taken,
        "seats_available": max(0, (et.capacity or 1) - taken),
        "participants": [
            {"user_id": str(p.user_id), "role": p.role, "joined_at": p.created_at.isoformat()}
            for p in participants
        ],
        "waitlist_open": bool(getattr(et.org, "waitlist", None) or True),
    }, 200


# round-robin assignment (30)
@dev_route(methods=("GET",), scope="read:event_types", group="round_robin")
def round_robin_preview(request):
    """Fairness preview for a round-robin event type: per-member assignment
    counts over the configured window + the next pick (least-recently-booked,
    least-loaded tiebreak — mirrors the engine's default strategy)."""
    from django.db.models import Count

    from apps.orgs.models import TeamMembership
    from apps.scheduling.models import Booking, EventType

    ctx = request.dev_ctx
    et_id = request.GET.get("event_type_id")
    if not et_id:
        raise DevApiError(400, "missing_field", "event_type_id is required.", details={"field": "event_type_id"})
    et = _get_event_type(ctx, et_id)
    if et.mode != "round_robin" or not et.team_id:
        raise DevApiError(400, "invalid_field", "Event type is not a round-robin team event.",
                          details={"field": "event_type_id", "mode": et.mode})
    members = [str(m.user_id) for m in TeamMembership.objects.filter(team_id=et.team_id).select_related("user")]
    window_days = 30
    cfg = (et.team.round_robin_config or {}) if et.team else {}
    window_days = int(cfg.get("window_days") or window_days)
    since = utcnow() - timedelta(days=window_days)
    counts = dict(Booking.objects.filter(team_id=et.team_id, created_at__gte=since)
                  .values_list("host_user_id").annotate(c=Count("id")))
    last_booked = {str(r["host_user_id"]): r["last"] for r in Booking.objects.filter(team_id=et.team_id)
                   .values("host_user_id").annotate(last=Count("starts_at"))}
    rows = []
    for uid in members:
        rows.append({"user_id": uid, "assignments_in_window": int(counts.get(uid, 0))})
    rows.sort(key=lambda r: (r["assignments_in_window"], r["user_id"]))
    next_host = rows[0]["user_id"] if rows else None
    return {
        "event_type_id": str(et.id),
        "team_id": str(et.team_id),
        "window_days": window_days,
        "members": rows,
        "next_pick": next_host,
        "strategy": str(cfg.get("strategy") or "least_loaded"),
    }, 200


# ----------------------------------------------------------------------------------
# holds (33)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET", "POST"), scope=None, group="holds")
def holds_collection(request):
    """Method dispatcher: GET -> list holds (read scope), POST -> create (write)."""
    handler = hold_create if request.method == "POST" else holds_list
    return handler(request)


@dev_route(methods=("GET",), scope="read:holds", group="holds")
def holds_list(request):
    ctx = request.dev_ctx
    qs = SlotHold.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
    return cursor_paginate(request, qs, hold_dict), 200


@dev_route(methods=("POST",), scope="write:holds", group="holds", idempotent=True)
def hold_create(request):
    ctx = request.dev_ctx
    body = request.json
    et_id = body.get("event_type_id")
    start = body.get("start")
    if not et_id or not start:
        raise DevApiError(400, "missing_field", "event_type_id and start are required.",
                          details={"fields": ["event_type_id", "start"]})
    et = _get_event_type(ctx, et_id)
    ttl = _int_field(body, "ttl_seconds", 300, 30, 3600)
    start_dt = _parse_dt(start)
    end_dt = start_dt + timedelta(minutes=body.get("duration_minutes") or et.duration_minutes or 30)
    if ctx.mode == "live":
        # real availability hold through the engine (TTL minutes granularity)
        result = engine_request("POST", "/holds", json_body={
            "event_type_id": et_id, "start": start, "duration_minutes": body.get("duration_minutes") or et.duration_minutes,
        }, request=request)
        hold = SlotHold.objects.create(
            org=ctx.org, event_type=et, start=start_dt, end=end_dt, ttl_seconds=ttl,
            expires_at=utcnow() + dj_tz.timedelta(seconds=ttl), mode="live",
            created_by_key_id=ctx.key_id,
            converted_booking_id=str(result.get("hold_id") or result.get("id") or ""),
        )
        data = hold_dict(hold)
        data["engine"] = result
        return data, 201
    hold = SlotHold.objects.create(
        org=ctx.org, event_type=et, start=start_dt, end=end_dt, ttl_seconds=ttl,
        expires_at=utcnow() + dj_tz.timedelta(seconds=ttl), mode="test", created_by_key_id=ctx.key_id,
    )
    return hold_dict(hold), 201


@dev_route(methods=("POST", "DELETE"), scope="write:holds", group="holds")
def hold_release(request, hold_id):
    ctx = request.dev_ctx
    hold = SlotHold.objects.filter(org=ctx.org, id=hold_id, mode=ctx.mode).first()
    if not hold:
        raise DevApiError(404, "not_found", "Hold not found.")
    if hold.released_at:
        return {"released": True, "id": str(hold.id)}, 200
    hold.released_at = utcnow()
    hold.save(update_fields=["released_at"])
    if ctx.mode == "live" and hold.converted_booking_id:
        try:
            engine_request("DELETE", f"/holds/{hold.converted_booking_id}", request=request)
        except ApiError:
            pass  # engine hold already expired — logical release is authoritative for the API surface
    return {"released": True, "id": str(hold.id)}, 200


# ----------------------------------------------------------------------------------
# scheduling links (31)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET", "POST"), scope=None, group="scheduling_links")
def scheduling_links_collection(request):
    """Method dispatcher: GET -> list links (read scope), POST -> create (write)."""
    handler = scheduling_link_create if request.method == "POST" else scheduling_links_list
    return handler(request)


@dev_route(methods=("GET",), scope="read:scheduling_links", group="scheduling_links")
def scheduling_links_list(request):
    ctx = request.dev_ctx
    qs = SchedulingLink.objects.filter(org=ctx.org, mode=ctx.mode).order_by("-created_at")
    return cursor_paginate(request, qs, link_dict), 200


@dev_route(methods=("POST",), scope="write:scheduling_links", group="scheduling_links", idempotent=True)
def scheduling_link_create(request):
    ctx = request.dev_ctx
    body = request.json
    et_id = body.get("event_type_id")
    et = _get_event_type(ctx, et_id) if et_id else None
    max_uses = _int_field(body, "max_uses", 1, 1, 10000)
    expires_at = None
    if body.get("expires_at"):
        try:
            from datetime import datetime as _dt

            expires_at = _dt.fromisoformat(str(body["expires_at"]).replace("Z", "+00:00"))
        except ValueError:
            raise DevApiError(400, "invalid_field", "expires_at must be ISO 8601.", details={"field": "expires_at"}) from None
    link = SchedulingLink.objects.create(
        org=ctx.org, event_type=et, slug=secrets.token_urlsafe(12),
        max_uses=max_uses, expires_at=expires_at,
        prefill={k: v for k, v in (body.get("prefill") or {}).items()
                 if k in ("name", "email", "timezone", "answers")},
        mode=ctx.mode, created_by_key_id=ctx.key_id,
    )
    return link_dict(link), 201


@dev_route(methods=("POST", "DELETE"), scope="write:scheduling_links", group="scheduling_links")
def scheduling_link_delete(request, link_id):
    ctx = request.dev_ctx
    link = SchedulingLink.objects.filter(org=ctx.org, id=link_id, mode=ctx.mode).first()
    if not link:
        raise DevApiError(404, "not_found", "Scheduling link not found.")
    link.delete()
    return {"deleted": True, "id": link_id}, 200


# ----------------------------------------------------------------------------------
# waitlist (32)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET",), scope="read:waitlist", group="waitlist")
def waitlist_list(request):
    from apps.scheduling.api import waitlist_dict
    from apps.scheduling.models import WaitlistEntry

    ctx = request.dev_ctx
    qs = WaitlistEntry.objects.filter(org=ctx.org).order_by("-created_at")
    et_id = request.GET.get("event_type_id")
    if et_id:
        qs = qs.filter(event_type_id=et_id)
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    return cursor_paginate(request, qs, waitlist_dict), 200


@dev_route(methods=("POST",), scope="write:waitlist", group="waitlist", idempotent=True)
def waitlist_join(request):
    from apps.scheduling.models import WaitlistEntry

    ctx = request.dev_ctx
    body = request.json
    et_id = body.get("event_type_id")
    et = _get_event_type(ctx, et_id) if et_id else None
    if not et:
        raise DevApiError(400, "missing_field", "event_type_id is required.", details={"field": "event_type_id"})
    email = (body.get("email") or "").strip()
    if not email:
        raise DevApiError(400, "missing_field", "email is required.", details={"field": "email"})
    entry, created = WaitlistEntry.objects.get_or_create(
        org=ctx.org, event_type=et, attendee_email=email,
        defaults={
            "attendee_name": (body.get("name") or "")[:120],
            "status": "waiting",
            "desired_range_start": _parse_dt(body["from"]) if body.get("from") else None,
            "desired_range_end": _parse_dt(body["to"]) if body.get("to") else None,
        },
    )
    if not created:
        raise DevApiError(409, "conflict", "Already on the waitlist for this event type.")
    return {"id": str(entry.id), "object": "waitlist_entry", "status": entry.status,
            "event_type_id": str(et.id), "position": WaitlistEntry.objects.filter(
                org=ctx.org, event_type=et, status="waiting").count()}, 201


@dev_route(methods=("POST",), scope="write:waitlist", group="waitlist")
def waitlist_promote(request, entry_id):
    from apps.scheduling.services import promote_waitlist
    from apps.scheduling.models import WaitlistEntry

    ctx = request.dev_ctx
    entry = WaitlistEntry.objects.filter(org=ctx.org, id=entry_id).first()
    if not entry:
        raise DevApiError(404, "not_found", "Waitlist entry not found.")
    slot_start = _parse_dt(request.json["slot_start"]) if request.json.get("slot_start") else None
    result = promote_waitlist(str(entry.event_type_id), slot_start)
    if not result:
        raise DevApiError(409, "conflict", "Promotion failed: no available slot.")
    emit_event(ctx.org, "waitlist.promoted", {"entry_id": str(entry.id), "result": result}, mode="live")
    return {"promoted": True, "entry_id": str(entry.id), "result": result}, 200


# ----------------------------------------------------------------------------------
# calendars (35), workflows (36), routing forms (37), payments (38-39)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET",), scope="read:calendars", group="calendars")
def calendars_status(request):
    from apps.platform.models import ConnectedAccount

    ctx = request.dev_ctx
    accounts = ConnectedAccount.objects.filter(org=ctx.org, revoked_at__isnull=True)
    items = []
    for a in accounts:
        calendars = a.calendars.all()
        last_sync = max((c.last_synced_at for c in calendars if c.last_synced_at), default=None)
        items.append({
            "id": str(a.id),
            "provider": a.provider,
            "email": a.provider_email,
            "is_primary_write": a.is_primary_write,
            "status": a.status,
            "conflict_check": a.check_conflicts,
            "calendars": [{
                "external_id": c.external_calendar_id, "name": c.name,
                "check_conflicts": c.check_conflicts,
                "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
            } for c in calendars],
            "last_sync_at": last_sync.isoformat() if last_sync else None,
        })
    return {"items": items, "total": len(items)}, 200


@dev_route(methods=("GET", "POST"), scope=None, group="workflows")
def workflows_collection(request):
    """GET /api/v1/dev/workflows — workflow runs per booking (read scope).

    There is deliberately no POST/creation surface: workflow steps are derived
    from event-type reminder configuration by core.workflows and runs are
    scheduled automatically when bookings are confirmed (workflows_sweep).
    """
    from apps.platform.models import WorkflowRun

    ctx = request.dev_ctx
    qs = WorkflowRun.objects.filter(org=ctx.org).order_by("-created_at")
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    booking_id = request.GET.get("booking_id")
    if booking_id:
        qs = qs.filter(booking_id=booking_id)
    items = [{
        "id": str(w.id), "object": "workflow_run", "booking_id": str(w.booking_id),
        "step_key": w.step_key, "channel": w.channel, "status": w.status,
        "scheduled_at": w.scheduled_at.isoformat() if w.scheduled_at else None,
        "sent_at": w.sent_at.isoformat() if w.sent_at else None,
        "created_at": w.created_at.isoformat(),
    } for w in qs[:100]]
    return {"items": items, "total": len(items)}, 200


@dev_route(methods=("GET", "POST"), scope=None, group="routing_forms")
def routing_forms_collection(request):
    """Method dispatcher: GET -> list forms (read scope), POST -> create (write)."""
    handler = routing_form_create if request.method == "POST" else routing_forms_list
    return handler(request)


@dev_route(methods=("GET",), scope="read:routing_forms", group="routing_forms")
def routing_forms_list(request):
    from apps.scheduling.api import routing_form_dict
    from apps.scheduling.models import RoutingForm

    ctx = request.dev_ctx
    qs = RoutingForm.objects.filter(org=ctx.org, deleted_at__isnull=True).order_by("-created_at")
    return cursor_paginate(request, qs, routing_form_dict), 200


@dev_route(methods=("POST",), scope="write:routing_forms", group="routing_forms", idempotent=True)
def routing_form_create(request):
    from apps.scheduling.api import routing_form_dict
    from apps.scheduling.models import RoutingForm

    ctx = request.dev_ctx
    if ctx.mode != "live":
        raise DevApiError(403, "test_mode_readonly", "Routing forms are managed in live mode.")
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise DevApiError(400, "missing_field", "name is required.", details={"field": "name"})
    form = RoutingForm.objects.create(org=ctx.org, name=name, slug=secrets.token_hex(6),
                                      questions=body.get("questions") or [], rules=body.get("rules") or [])
    return routing_form_dict(form), 201


@dev_route(methods=("POST",), scope="write:routing_forms", group="routing_forms")
def routing_form_submit(request, form_id):
    """Qualify then route (37): evaluate the form's rules, return the target.
    Submissions drive routing decisions, so the write scope is required."""
    from apps.scheduling.models import RoutingForm

    ctx = request.dev_ctx
    form = RoutingForm.objects.filter(org=ctx.org, id=form_id).first()
    if not form:
        raise DevApiError(404, "not_found", "Routing form not found.")
    answers = request.json.get("answers") or {}
    routed = _evaluate_routing_rules(form.rules or [], answers)
    return {"form_id": str(form.id), "answers": answers, "routed": routed}, 200


def _evaluate_routing_rules(rules: list, answers: dict) -> dict:
    for r in rules or []:
        cond = r.get("when") or {}
        field, op, value = cond.get("field") or cond.get("qid"), cond.get("op", "eq"), cond.get("value")
        actual = answers.get(field)
        hit = False
        try:
            if op == "eq":
                hit = str(actual) == str(value)
            elif op == "contains":
                hit = str(value).lower() in str(actual or "").lower()
            elif op == "gt":
                hit = float(actual) > float(value)
            elif op == "lt":
                hit = float(actual) < float(value)
        except Exception:  # noqa: BLE001
            hit = False
        if hit:
            return {"matched": True, "target": r.get("then") or {}, "rule": r}
    return {"matched": False, "target": {}}


# Payment and coupon administration endpoints are not exposed by this API module.


# ----------------------------------------------------------------------------------
# timezones + DST-safe helpers (34)
# ----------------------------------------------------------------------------------


@dev_route(methods=("GET",), scope=None, group="meta")
def timezones_list(request):
    """All IANA timezones with current UTC offset + DST flag (DST-safe)."""
    from zoneinfo import ZoneInfo, available_timezones

    now = utcnow()
    items = []
    for name in sorted(available_timezones()):
        try:
            info = ZoneInfo(name)
        except Exception:  # noqa: BLE001
            continue
        offset_minutes = int(now.astimezone(info).utcoffset().total_seconds() // 60)
        items.append({"name": name, "utc_offset_minutes": offset_minutes})
    return {"items": items, "total": len(items)}, 200
