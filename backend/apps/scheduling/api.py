"""scheduling.api — event types, availability, bookings (host side), calendar,
waitlist, series, routing forms, customers and resources.

Org isolation: org-scoped endpoints resolve ``org_slug`` from the URL kwarg,
query string or JSON body and run the same anti-enumeration pre-check as
``apps.orgs.api.org_route`` — a caller with no active membership (and who is
not a platform admin) gets **404**, never 403, so the existence of an
organization is never leaked. The RBAC permission itself is still enforced by
core.api's perm machinery (members without the permission get 403).

Booking lifecycle mutations (complete / no-show / approve / reassign / notes)
are implemented with direct ORM updates + BookingEvent trail + webhook-dispatch
outbox rows — the same constraints the FastAPI engine enforces. Reschedule and
cancel are PROXIED to the engine via core.engine_client (the engine owns slot
re-assignment logic); Django never re-implements it.
"""
from __future__ import annotations

import calendar as _cal
import csv
import functools
import uuid

from django.views.decorators.csrf import csrf_exempt
import json
import re
from datetime import date, datetime, time, timedelta, timezone as _tz

from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q
from django.http import HttpResponse

from aether_shared.enums import ACTIVE_BOOKING_STATUSES, BOOKING_STATUSES, RESOURCE_TYPES
from aether_shared.ics import booking_ics
from aether_shared.utils import slugify, utcnow
from aether_shared.validation import ValidationError, validate_questions

from core.api import ApiError, api_route, error_response, paginate
from core.audit import audit
from core.auth import resolve_auth

from apps.scheduling.models import BlockedDate, Booking, BookingEvent, EventType, Resource, RoutingForm

UTC = _tz.utc
BOOKING_STATUS_VALUES = BOOKING_STATUSES

# --------------------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------------------


def _no_content() -> HttpResponse:
    return HttpResponse(status=204)


def _actor(request):
    from apps.accounts.models import User

    return User.objects.filter(id=request.auth.user_id).first()


def _is_admin(request) -> bool:
    return bool(request.auth and request.auth.is_platform_admin)


def _membership(request, org):
    from apps.orgs.models import Membership

    return Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").first()


def _org_guard(request, org):
    """404 for non-members (anti-enumeration). Returns the membership or None for admins."""
    if _is_admin(request):
        return None
    m = _membership(request, org)
    if not m:
        raise ApiError(404, "not_found", "Organization not found.")
    return m


def _require_org_perm(request, org, perm: str) -> None:
    from core.permissions import has_permission

    m = _org_guard(request, org)
    if _is_admin(request):
        return
    if not has_permission(m.role, str(org.id), perm):
        raise ApiError(403, "forbidden", f"Missing permission: {perm}")


def _resolve_org_slug(request):
    """Resolve the org for query/body ``org_slug`` (scheduling endpoints carry
    org scope in the query string / body, not the path). Unknown slug -> 404."""
    from apps.orgs.models import Organization

    slug = request.GET.get("org_slug")
    if not slug and request.method not in ("GET", "HEAD", "OPTIONS"):
        slug = request.json.get("org_slug")
    if not slug:
        return None
    org = Organization.objects.filter(slug=slug, status__in=("active", "suspended")).first()
    if not org:
        raise ApiError(404, "not_found", "Organization not found.")
    return org


def _pre_check_org(request, kwargs) -> None:
    """Anti-enumeration pre-check BEFORE api_route dispatch (mirrors
    apps.orgs.api._anti_enumeration): 404 for non-members, so callers can never
    distinguish "org exists but you lack permission" from "org not found"."""
    from apps.orgs.models import Membership, Organization

    slug = kwargs.get("org_slug") or request.GET.get("org_slug")
    if not slug and request.method not in ("GET", "HEAD", "OPTIONS"):
        try:
            body = json.loads(request.body.decode("utf-8")) if request.body else {}
        except Exception:
            body = {}
        if isinstance(body, dict):
            slug = body.get("org_slug")
    if not slug:
        return
    org = Organization.objects.filter(slug=slug, status__in=("active", "suspended")).first()
    if org is None:
        raise ApiError(404, "not_found", "Organization not found.")
    ctx = resolve_auth(request)
    if ctx is None:
        return  # unauthenticated -> core.api returns 401
    if ctx.kind == "api_key":
        if ctx.org_id != str(org.id):
            raise ApiError(404, "not_found", "Organization not found.")
        return
    if ctx.is_platform_admin:
        return
    if not Membership.objects.filter(org=org, user_id=ctx.user_id, status="active").exists():
        raise ApiError(404, "not_found", "Organization not found.")


def org_scoped(methods=("GET",), *, perm: str, rate: str | None = None):
    """api_route wrapper for org-scoped scheduling endpoints: resolves org_slug
    from kwarg / query / body, 404s non-members first, then applies ``perm``."""

    def deco(view):
        protected = api_route(methods=methods, auth="user", perm=perm, rate=rate)(view)

        @functools.wraps(protected)
        def wrapper(request, *args, **kwargs):
            try:
                _pre_check_org(request, kwargs)
            except ApiError as exc:
                return error_response(exc.status, exc.code, exc.message, exc.details)
            return protected(request, *args, **kwargs)

        return wrapper

    return deco


def _personal_org(user):
    """The user's auto-created personal workspace (first org they own)."""
    from apps.orgs.models import Organization

    return Organization.objects.filter(owner=user).order_by("created_at").first()


def _parse_dt(value, field: str = "datetime") -> datetime:
    s = str(value or "").strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            d = date.fromisoformat(s[:10])
            dt = datetime(d.year, d.month, d.day)
        except ValueError:
            raise ApiError(400, "invalid_datetime", f"Field '{field}' must be an ISO datetime.") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _parse_time(value) -> time:
    try:
        return time.fromisoformat(str(value).strip())
    except Exception:
        raise ApiError(400, "invalid_time", "Time fields must be HH:MM or HH:MM:SS.") from None


# integer event-type fields with their DB-constraint lower bounds (the model
# CheckConstraints turn negatives into 500s, so parse-time validation is needed)
ET_INT_FIELD_MINIMUMS = {
    "duration_minutes": 1,
    "buffer_before_minutes": 0,
    "buffer_after_minutes": 0,
    "minimum_notice_minutes": 0,
    "booking_horizon_days": 0,
    "capacity": 1,
}


def _safe_int(value, field: str, minimum: int | None = None) -> int:
    """Strict integer body-field parse: bools and non-numeric values are
    rejected with 400 invalid_input (never a silent int() coercion or a 500
    from a DB check constraint)."""
    if isinstance(value, bool):
        raise ApiError(400, "invalid_input", f"Field '{field}' must be an integer.")
    try:
        if isinstance(value, float):
            if not value.is_integer():
                raise ValueError
            parsed = int(value)
        else:
            parsed = int(str(value).strip())
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_input", f"Field '{field}' must be an integer.") from None
    if minimum is not None and parsed < minimum:
        raise ApiError(400, "invalid_input", f"Field '{field}' must be >= {minimum}.")
    return parsed


def _parse_rules(raw) -> list[dict]:
    """Normalize weekly rules into {day_of_week, start_time, end_time} dicts.
    Accepts both wire shapes:
      * legacy API:   [{day_of_week, start_time, end_time}]
      * dashboard:    [{day, enabled, intervals: [{start, end}]}]
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ApiError(400, "invalid_rules", "Field 'rules' must be a list.")
    out: list[dict] = []
    for r in raw:
        if not isinstance(r, dict):
            raise ApiError(400, "invalid_rules", "Each rule must be an object.")
        if "intervals" in r:
            # dashboard DayRule shape — one entry per weekday, optional intervals
            try:
                dow = int(r.get("day", r.get("day_of_week")))
            except (TypeError, ValueError):
                raise ApiError(400, "invalid_rules", "day must be an integer 0-6.") from None
            if not 0 <= dow <= 6:
                raise ApiError(400, "invalid_rules", "day must be 0-6.")
            if not r.get("enabled", True):
                continue  # disabled day contributes no working hours
            intervals = r.get("intervals")
            if not isinstance(intervals, list):
                raise ApiError(400, "invalid_rules", "intervals must be a list of {start, end}.")
            for iv in intervals:
                if not isinstance(iv, dict):
                    raise ApiError(400, "invalid_rules", "Each interval must be an object.")
                start = _parse_time(iv.get("start"))
                end = _parse_time(iv.get("end"))
                if start >= end:
                    raise ApiError(400, "invalid_rules", "start must be before end.")
                out.append({"day_of_week": dow, "start_time": start, "end_time": end})
            continue
        try:
            dow = int(r.get("day_of_week"))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_rules", "day_of_week must be an integer 0-6.") from None
        if not 0 <= dow <= 6:
            raise ApiError(400, "invalid_rules", "day_of_week must be 0-6.")
        start = _parse_time(r.get("start_time"))
        end = _parse_time(r.get("end_time"))
        if start >= end:
            raise ApiError(400, "invalid_rules", "start_time must be before end_time.")
        out.append({"day_of_week": dow, "start_time": start, "end_time": end})
    return out


def _parse_override_rows(raw) -> list[dict]:
    """Normalize the dashboard override list into AvailabilityOverride kwargs.
    Accepts {date, start_time, end_time, is_unavailable?} and the dashboard's
    {date, start, end, is_off?} aliases."""
    if not isinstance(raw, list):
        raise ApiError(400, "invalid_overrides", "Field 'overrides' must be a list.")
    out: list[dict] = []
    for o in raw:
        if not isinstance(o, dict):
            raise ApiError(400, "invalid_overrides", "Each override must be an object.")
        try:
            d = date.fromisoformat(str(o.get("date") or "")[:10])
        except ValueError:
            raise ApiError(400, "invalid_date", "Override 'date' must be YYYY-MM-DD.") from None
        is_off = bool(o.get("is_off", o.get("is_unavailable", False)))
        raw_start = o.get("start_time", o.get("start"))
        raw_end = o.get("end_time", o.get("end"))
        start = _parse_time(raw_start) if raw_start else None
        end = _parse_time(raw_end) if raw_end else None
        if not is_off and (start is None or end is None):
            raise ApiError(400, "invalid_override", "Open overrides need start and end times.")
        if start and end and start >= end:
            raise ApiError(400, "invalid_override", "start must be before end.")
        out.append({
            "date": d, "start_time": None if is_off else start,
            "end_time": None if is_off else end,
            "is_unavailable": is_off, "reason": str(o.get("reason") or ""),
        })
    return out


def _parse_blocked_ranges(raw) -> list[dict]:
    """Normalize blocked ranges ({start_date, end_date, reason?}) into
    BlockedDate kwargs: dates become half-open datetimes [start 00:00,
    end+1day 00:00) so single-day and multi-day blocks both validate."""
    if not isinstance(raw, list):
        raise ApiError(400, "invalid_blocked_ranges", "Field 'blocked_ranges' must be a list.")
    out: list[dict] = []
    for r in raw:
        if not isinstance(r, dict):
            raise ApiError(400, "invalid_blocked_ranges", "Each blocked range must be an object.")
        try:
            start_d = date.fromisoformat(str(r.get("start_date") or "")[:10])
            end_d = date.fromisoformat(str(r.get("end_date") or "")[:10])
        except ValueError:
            raise ApiError(400, "invalid_date", "Blocked range dates must be YYYY-MM-DD.") from None
        if end_d < start_d:
            raise ApiError(400, "invalid_range", "end_date must be on or after start_date.")
        out.append({
            "start_at": datetime(start_d.year, start_d.month, start_d.day, tzinfo=UTC),
            "end_at": datetime(end_d.year, end_d.month, end_d.day, tzinfo=UTC) + timedelta(days=1),
            "reason": str(r.get("reason") or ""),
        })
    return out


def _booking_filters(request, qs):
    status = request.GET.get("status")
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        bad = [s for s in statuses if s not in BOOKING_STATUS_VALUES]
        if bad:
            raise ApiError(400, "invalid_filter", f"Unknown status: {', '.join(bad)}")
        qs = qs.filter(status__in=statuses)
    event_type_id = request.GET.get("event_type_id") or request.GET.get("event_type")
    if event_type_id:
        qs = qs.filter(event_type_id=event_type_id)
    host_user_id = request.GET.get("host_user_id") or request.GET.get("host")
    if host_user_id:
        qs = qs.filter(host_user_id=host_user_id)
    date_from = request.GET.get("date_from")
    if date_from:
        qs = qs.filter(starts_at__gte=_parse_dt(date_from, "date_from"))
    date_to = request.GET.get("date_to")
    if date_to:
        qs = qs.filter(starts_at__lte=_parse_dt(date_to, "date_to"))
    q = request.GET.get("q")
    if q:
        qs = qs.filter(Q(attendee_name__icontains=q) | Q(attendee_email__icontains=q))
    return qs


# --------------------------------------------------------------------------------------
# serializers
# --------------------------------------------------------------------------------------


def event_type_dict(et, *, detail: bool = False) -> dict:
    data = {
        "id": str(et.id),
        "org_id": str(et.org_id),
        "owner_user_id": str(et.owner_user_id) if et.owner_user_id else None,
        "team_id": str(et.team_id) if et.team_id else None,
        "name": et.name,
        "slug": et.slug,
        "description": et.description,
        "duration_minutes": et.duration_minutes,
        "duration_options": et.effective_durations,
        "location_type": et.location_type,
        "location_value": et.location_value,
        "color": et.color,
        "visibility": et.visibility,
        "questions": et.questions or [],
        "confirmation_message": et.confirmation_message,
        "redirect_url": et.redirect_url,
        "reminders": et.reminders or [],
        "required_resource_ids": [str(r) for r in et.required_resources.values_list("id", flat=True)],
        "buffer_before_minutes": et.buffer_before_minutes,
        "buffer_after_minutes": et.buffer_after_minutes,
        "minimum_notice_minutes": et.minimum_notice_minutes,
        "booking_horizon_days": et.booking_horizon_days,
        "capacity": et.capacity,
        "requires_approval": et.requires_approval,
        "requires_payment": et.requires_payment,
        "status": et.status,
        "created_at": et.created_at.isoformat(),
        "updated_at": et.updated_at.isoformat(),
    }
    if detail:
        cutoff = utcnow() - timedelta(days=30)
        data["usage"] = {
            "bookings_30d": et.bookings.filter(created_at__gte=cutoff).count(),
            "upcoming_count": et.bookings.filter(
                starts_at__gt=utcnow(), status__in=ACTIVE_BOOKING_STATUSES
            ).count(),
            "conversion": None,  # filled by analytics once funnel data matures
        }
    return data


def schedule_dict(s) -> dict:
    """Serializer for availability schedules. Rules carry BOTH key styles —
    the legacy start_time/end_time and the dashboard's start/end aliases —
    so SPA and API consumers work either way. blocked_ranges are the user's
    BlockedDate rows rendered as inclusive dates (the dashboard wire shape)."""
    return {
        "id": str(s.id),
        "user_id": str(s.user_id),
        "org_id": str(s.org_id) if s.org_id else None,
        "name": s.name,
        "timezone": s.timezone,
        "is_default": s.is_default,
        "rules": [
            {
                "id": r.id,
                "day_of_week": r.day_of_week,
                "start_time": r.start_time.isoformat(),
                "end_time": r.end_time.isoformat(),
                "start": r.start_time.isoformat(),
                "end": r.end_time.isoformat(),
            }
            for r in s.rules.all().order_by("day_of_week", "start_time")
        ],
        "overrides": [
            {
                "id": o.id,
                "date": o.date.isoformat(),
                "start_time": o.start_time.isoformat() if o.start_time else None,
                "end_time": o.end_time.isoformat() if o.end_time else None,
                "start": o.start_time.isoformat() if o.start_time else None,
                "end": o.end_time.isoformat() if o.end_time else None,
                "is_unavailable": o.is_unavailable,
                "reason": o.reason,
            }
            for o in s.overrides.all().order_by("date")
        ],
        "blocked_ranges": [
            {
                "id": bd.id,
                "start_date": bd.start_at.date().isoformat(),
                "end_date": (bd.end_at - timedelta(seconds=1)).date().isoformat(),
                "reason": bd.reason,
            }
            for bd in BlockedDate.objects.filter(user=s.user).order_by("start_at")
        ],
        "created_at": s.created_at.isoformat(),
    }


def blocked_date_dict(b) -> dict:
    return {
        "id": b.id,
        "user_id": str(b.user_id),
        "start_at": b.start_at.isoformat(),
        "end_at": b.end_at.isoformat(),
        "reason": b.reason,
        "created_at": b.created_at.isoformat(),
    }


def booking_list_dict(b) -> dict:
    et = b.event_type
    host = b.host_user
    return {
        "id": str(b.id),
        "org_id": str(b.org_id),
        "event_type": {"id": str(et.id), "name": et.name, "slug": et.slug, "color": et.color},
        "host_user_id": str(b.host_user_id),
        "host_name": host.display_name or host.full_name or host.email,
        "team_id": str(b.team_id) if b.team_id else None,
        "series_id": str(b.series_id) if b.series_id else None,
        "starts_at": b.starts_at.isoformat(),
        "ends_at": b.ends_at.isoformat(),
        "duration_minutes": b.duration_minutes,
        "status": b.status,
        "location_type": b.location_type,
        "location_value": b.location_value,
        "attendee_name": b.attendee_name,
        "attendee_email": b.attendee_email,
        "attendee_timezone": b.attendee_timezone,
        "created_at": b.created_at.isoformat(),
    }


def booking_detail_dict(b) -> dict:
    data = booking_list_dict(b)
    data.update(
        {
            "answers": b.answers or {},
            "internal_notes": b.internal_notes,
            "exclusive_slot": b.exclusive_slot,
            "cancellation_reason": b.cancellation_reason,
            "cancelled_at": b.cancelled_at.isoformat() if b.cancelled_at else None,
            "cancelled_by": str(b.cancelled_by_id) if b.cancelled_by_id else None,
            "approved_at": b.approved_at.isoformat() if b.approved_at else None,
            "completed_at": b.completed_at.isoformat() if b.completed_at else None,
            "no_show_at": b.no_show_at.isoformat() if b.no_show_at else None,
            "hold_expires_at": b.hold_expires_at.isoformat() if b.hold_expires_at else None,
            "events": [
                {
                    "id": e.id,
                    "event_type": e.event_type,
                    "actor_user_id": str(e.actor_user_id) if e.actor_user_id else None,
                    "metadata": e.metadata or {},
                    "created_at": e.created_at.isoformat(),
                }
                for e in b.events.all().order_by("created_at", "id")
            ],
            "resource_reservations": [
                {
                    "id": r.id,
                    "resource_id": str(r.resource_id),
                    "is_active": r.is_active,
                    "starts_at": r.time_range.lower.isoformat() if r.time_range and r.time_range.lower else None,
                    "ends_at": r.time_range.upper.isoformat() if r.time_range and r.time_range.upper else None,
                }
                for r in b.resource_reservations.all()
            ],
            "participants": [str(p.user_id) for p in b.participants.all()],
        }
    )
    return data


def waitlist_dict(w) -> dict:
    return {
        "id": str(w.id),
        "org_id": str(w.org_id),
        "event_type_id": str(w.event_type_id),
        "host_user_id": str(w.host_user_id) if w.host_user_id else None,
        "attendee_name": w.attendee_name,
        "attendee_email": w.attendee_email,
        "status": w.status,
        "priority": w.priority,
        "desired_range_start": w.desired_range_start.isoformat() if w.desired_range_start else None,
        "desired_range_end": w.desired_range_end.isoformat() if w.desired_range_end else None,
        "promoted_expires_at": w.promoted_expires_at.isoformat() if w.promoted_expires_at else None,
        "created_at": w.created_at.isoformat(),
    }


def series_dict(s) -> dict:
    return {
        "id": str(s.id),
        "org_id": str(s.org_id),
        "event_type_id": str(s.event_type_id),
        "host_user_id": str(s.host_user_id),
        "rrule": s.rrule,
        "duration_minutes": s.duration_minutes,
        "starts_at": s.starts_at.isoformat(),
        "timezone": s.timezone,
        "attendee_name": s.attendee_name,
        "attendee_email": s.attendee_email,
        "status": s.status,
        "instances_count": s.instances.count(),
        "created_at": s.created_at.isoformat(),
    }


def routing_form_dict(f) -> dict:
    return {
        "id": str(f.id),
        "org_id": str(f.org_id),
        "name": f.name,
        "slug": f.slug,
        "questions": f.questions or [],
        "rules": f.rules or [],
        "default_event_type_id": str(f.default_event_type_id) if f.default_event_type_id else None,
        "is_active": f.is_active,
        "created_at": f.created_at.isoformat(),
        "updated_at": f.updated_at.isoformat(),
    }


def resource_dict(r) -> dict:
    return {
        "id": str(r.id),
        "org_id": str(r.org_id),
        "name": r.name,
        "type": r.type,
        "description": r.description,
        "capacity": r.capacity,
        "timezone": r.timezone,
        "status": r.status,
        "rules": [
            {
                "id": rule.id,
                "day_of_week": rule.day_of_week,
                "start_time": rule.start_time.isoformat(),
                "end_time": rule.end_time.isoformat(),
            }
            for rule in r.rules.all().order_by("day_of_week", "start_time")
        ],
        "created_at": r.created_at.isoformat(),
    }


def _webhook_minimal(b) -> dict:
    return {
        "id": str(b.id),
        "event_type_id": str(b.event_type_id),
        "host_user_id": str(b.host_user_id),
        "starts_at": b.starts_at.isoformat(),
        "ends_at": b.ends_at.isoformat(),
        "status": b.status,
        "attendee_name": b.attendee_name,
        "attendee_email": b.attendee_email,
    }


def _dispatch_webhook(b, event: str, extra: dict | None = None) -> None:
    """Transactional outbox row; the process_outbox task fans out to org webhooks."""
    from apps.platform.models import OutboxEvent

    payload = {"event": event, "booking": _webhook_minimal(b), "org_id": str(b.org_id)}
    if extra:
        payload.update(extra)
    OutboxEvent.objects.create(event_type="webhook.dispatch", payload=payload)


# --------------------------------------------------------------------------------------
# event types
# --------------------------------------------------------------------------------------

ET_SIMPLE_FIELDS = (
    "name", "description", "duration_minutes", "location_type", "location_value", "color",
    "visibility", "confirmation_message", "redirect_url", "reminders",
    "buffer_before_minutes", "buffer_after_minutes", "minimum_notice_minutes",
    "booking_horizon_days", "capacity", "requires_approval", "requires_payment",
)


def _validate_questions_or_400(questions):
    try:
        return validate_questions(questions if isinstance(questions, list) else [])
    except ValidationError as exc:
        raise ApiError(400, "invalid_questions", str(exc)) from exc


def _validate_duration_options(options):
    if options is None:
        return None
    if not isinstance(options, list) or not all(
        isinstance(d, int) and not isinstance(d, bool) and d > 0 for d in options
    ):
        raise ApiError(400, "invalid_duration_options", "duration_options must be a list of positive integers.")
    return options


def _unique_event_type_slug(base: str, *, owner_user=None, team=None, exclude_id=None) -> str:
    """Slug auto-derivation with "-2", "-3" suffixes; uniqueness scope follows
    the DB constraints: (owner_user, slug) for personal/org ETs, (team, slug)
    for team-owned ETs. Soft-deleted rows don't block reuse."""
    base = slugify(base)
    candidate, n = base, 1
    while True:
        qs = EventType.objects.all()
        if team is not None:
            qs = qs.filter(team=team)
        else:
            qs = qs.filter(owner_user=owner_user, team__isnull=True)
        if exclude_id:
            qs = qs.exclude(id=exclude_id)
        if not qs.filter(slug=candidate, deleted_at__isnull=True).exists():
            return candidate
        n += 1
        candidate = f"{base}-{n}"


def _resolve_owner_team(request, org, body):
    team_slug = body.get("team_slug")
    if not team_slug:
        return _actor(request), None
    from apps.orgs.models import Team

    team = Team.objects.filter(org=org, slug=team_slug, deleted_at__isnull=True).first()
    if not team:
        raise ApiError(400, "invalid_team", "Team not found in this organization.")
    return None, team


@csrf_exempt
def event_types_route(request):
    handler = {"GET": event_types_list, "POST": event_type_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request)


@api_route(methods=("GET",), auth="user")
def event_types_list(request):
    org = _resolve_org_slug(request)
    if org is not None:
        _require_org_perm(request, org, "event_types.view")
        qs = EventType.objects.filter(org=org, deleted_at__isnull=True)
    else:
        user = _actor(request)
        porg = _personal_org(user)
        cond = Q(owner_user=user)
        if porg is not None:
            cond |= Q(org=porg)
        qs = EventType.objects.filter(cond, deleted_at__isnull=True).distinct()
    qs = qs.select_related("org", "owner_user", "team").order_by("-created_at")
    return paginate(request, qs, event_type_dict)


@api_route(methods=("POST",), auth="user")
def event_type_create(request):
    body = request.json
    org = _resolve_org_slug(request)
    if org is not None:
        _require_org_perm(request, org, "event_types.manage")
        owner_user, team = _resolve_owner_team(request, org, body)
    else:
        # personal event type: no org_slug -> caller's personal workspace
        user = _actor(request)
        org = _personal_org(user)
        if org is None:
            from apps.orgs.models import Membership, Organization
            from apps.orgs.services import unique_org_slug

            org = Organization.objects.create(
                name=f"{user.full_name or user.email.split('@')[0]}'s Workspace",
                slug=unique_org_slug(slugify(user.full_name or user.email.split("@")[0])),
                owner=user,
            )
            Membership.objects.create(org=org, user=user, role="owner", status="active")
        owner_user, team = user, None

    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    # plan quota: event types per organization (personal workspace orgs use the
    # organization default access profile)
    from core.entitlements import enforce_limit

    enforce_limit(org, "max_event_types", EventType.objects.filter(org=org, deleted_at__isnull=True).count(), "event types")
    questions = _validate_questions_or_400(body.get("questions"))
    duration_options = _validate_duration_options(body.get("duration_options"))
    if body.get("visibility") not in (None, "public", "private", "hidden"):
        raise ApiError(400, "invalid_visibility", "visibility must be public, private or hidden.")

    et = EventType(
        org=org,
        owner_user=owner_user,
        team=team,
        name=name,
        slug=_unique_event_type_slug(body.get("slug") or name, owner_user=owner_user, team=team),
        description=str(body.get("description") or ""),
        location_type=body.get("location_type") or "video",
        location_value=str(body.get("location_value") or ""),
        color=body.get("color") or "#4F46E5",
        visibility=body.get("visibility") or "public",
        questions=questions,
        confirmation_message=str(body.get("confirmation_message") or ""),
        redirect_url=str(body.get("redirect_url") or ""),
        reminders=body.get("reminders") or [],
        duration_options=duration_options if duration_options is not None else [],
    )
    for field, minimum in ET_INT_FIELD_MINIMUMS.items():
        if body.get(field) is not None:
            setattr(et, field, _safe_int(body[field], field, minimum))
    for field in ("requires_approval", "requires_payment"):
        if body.get(field) is not None:
            setattr(et, field, bool(body[field]))
    et.save()

    audit(
        "event_type.created",
        actor_id=request.auth.user_id, org_id=str(org.id),
        target_type="event_type", target_id=str(et.id),
        metadata={"name": et.name, "slug": et.slug}, request=request,
    )
    return event_type_dict(et, detail=True), 201


def _get_event_type(request, event_type_id, *, allow_deleted=False):
    et = (
        EventType.objects.select_related("org", "owner_user", "team")
        .filter(id=event_type_id)
        .first()
    )
    if et is None or (et.deleted_at and not allow_deleted):
        raise ApiError(404, "not_found", "Event type not found.")
    if _is_admin(request):
        return et
    if _membership(request, et.org) is None:
        raise ApiError(404, "not_found", "Event type not found.")
    return et


def _require_event_type_perm(request, et, perm: str) -> None:
    """Perm check for event-type endpoints that carry no org_slug param."""
    if _is_admin(request):
        return
    from core.permissions import has_permission

    m = _membership(request, et.org)
    if m is None:
        raise ApiError(404, "not_found", "Event type not found.")
    if not has_permission(m.role, str(et.org_id), perm):
        raise ApiError(403, "forbidden", f"Missing permission: {perm}")


@csrf_exempt
def event_type_detail_route(request, event_type_id):
    handler = {
        "GET": event_type_detail,
        "PATCH": event_type_update,
        "DELETE": event_type_delete,
    }.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, event_type_id=event_type_id)


@api_route(methods=("GET",), auth="user")
def event_type_detail(request, event_type_id):
    et = _get_event_type(request, event_type_id)
    return event_type_dict(et, detail=True)


@api_route(methods=("PATCH",), auth="user")
def event_type_update(request, event_type_id):
    et = _get_event_type(request, event_type_id)
    _require_event_type_perm(request, et, "event_types.manage")
    body = request.json
    changed = []
    if "questions" in body:
        et.questions = _validate_questions_or_400(body.get("questions"))
        changed.append("questions")
    if "duration_options" in body:
        et.duration_options = _validate_duration_options(body.get("duration_options")) or []
        changed.append("duration_options")
    if "slug" in body and body["slug"]:
        new_slug = slugify(body["slug"])
        owner_or_team = et.team or et.owner_user
        if (
            EventType.objects.filter(slug=new_slug, deleted_at__isnull=True)
            .filter(Q(team=et.team) if et.team else Q(owner_user=et.owner_user, team__isnull=True))
            .exclude(id=et.id)
            .exists()
        ):
            raise ApiError(409, "slug_exists", "An event type with this slug already exists.")
        et.slug = new_slug
        changed.append("slug")
    for field in ET_SIMPLE_FIELDS:
        if field not in body:
            continue
        value = body[field]
        if field in ("requires_approval", "requires_payment"):
            value = bool(value)
        elif field in ET_INT_FIELD_MINIMUMS:
            value = _safe_int(value, field, ET_INT_FIELD_MINIMUMS[field])
        setattr(et, field, value)
        changed.append(field)
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    et.save()
    audit(
        "event_type.updated",
        actor_id=request.auth.user_id, org_id=str(et.org_id),
        target_type="event_type", target_id=str(et.id),
        metadata={"fields": changed}, request=request,
    )
    return event_type_dict(et, detail=True)


@api_route(methods=("DELETE",), auth="user")
def event_type_delete(request, event_type_id):
    et = _get_event_type(request, event_type_id)
    _require_event_type_perm(request, et, "event_types.manage")
    et.deleted_at = utcnow()
    et.save(update_fields=["deleted_at", "updated_at"])
    audit(
        "event_type.deleted",
        actor_id=request.auth.user_id, org_id=str(et.org_id),
        target_type="event_type", target_id=str(et.id), request=request,
    )
    return _no_content()


@api_route(methods=("POST",), auth="user")
def event_type_restore(request, event_type_id):
    et = _get_event_type(request, event_type_id, allow_deleted=True)
    _require_event_type_perm(request, et, "event_types.manage")
    et.deleted_at = None
    if et.status == "deleted":
        et.status = "active"
    et.save(update_fields=["deleted_at", "status", "updated_at"])
    return event_type_dict(et, detail=True)


@api_route(methods=("POST",), auth="user")
def event_type_archive(request, event_type_id):
    et = _get_event_type(request, event_type_id)
    _require_event_type_perm(request, et, "event_types.manage")
    et.status = "archived"
    et.save(update_fields=["status", "updated_at"])
    audit(
        "event_type.archived",
        actor_id=request.auth.user_id, org_id=str(et.org_id),
        target_type="event_type", target_id=str(et.id), request=request,
    )
    return event_type_dict(et, detail=True)


@api_route(methods=("POST",), auth="user")
def event_type_duplicate(request, event_type_id):
    et = _get_event_type(request, event_type_id)
    _require_event_type_perm(request, et, "event_types.manage")
    dup = EventType(
        org=et.org,
        owner_user=et.owner_user,
        team=et.team,
        name=et.name,
        slug=_unique_event_type_slug(f"{et.slug}-copy", owner_user=et.owner_user, team=et.team),
        description=et.description,
        duration_minutes=et.duration_minutes,
        duration_options=list(et.duration_options or []),
        location_type=et.location_type,
        location_value=et.location_value,
        color=et.color,
        visibility=et.visibility,
        questions=list(et.questions or []),
        confirmation_message=et.confirmation_message,
        redirect_url=et.redirect_url,
        reminders=list(et.reminders or []),
        buffer_before_minutes=et.buffer_before_minutes,
        buffer_after_minutes=et.buffer_after_minutes,
        minimum_notice_minutes=et.minimum_notice_minutes,
        booking_horizon_days=et.booking_horizon_days,
        capacity=et.capacity,
        requires_approval=et.requires_approval,
        requires_payment=et.requires_payment,
        status="active",
    )
    dup.save()
    from apps.scheduling.models import EventTypeResource

    for link in EventTypeResource.objects.filter(event_type=et):
        EventTypeResource.objects.create(event_type=dup, resource=link.resource)
    audit(
        "event_type.created",
        actor_id=request.auth.user_id, org_id=str(et.org_id),
        target_type="event_type", target_id=str(dup.id),
        metadata={"copied_from": str(et.id)}, request=request,
    )
    return event_type_dict(dup, detail=True), 201


@api_route(methods=("POST",), auth="user")
def event_type_transfer(request, event_type_id):
    et = _get_event_type(request, event_type_id)
    _require_event_type_perm(request, et, "org.edit")
    body = request.json
    team_slug = body.get("team_slug")
    owner_user_id = body.get("owner_user_id")
    if bool(team_slug) == bool(owner_user_id):
        raise ApiError(400, "missing_field", "Provide exactly one of 'team_slug' or 'owner_user_id'.")
    if team_slug:
        from apps.orgs.models import Team

        team = Team.objects.filter(org=et.org, slug=team_slug, deleted_at__isnull=True).first()
        if not team:
            raise ApiError(400, "invalid_team", "Team not found in this organization.")
        et.team = team
        et.owner_user = None
        target = f"team:{team.slug}"
    else:
        from apps.orgs.models import Membership

        new_owner = _actor(request) if str(owner_user_id or "") == str(request.auth.user_id) else None
        if new_owner is None:
            from apps.accounts.models import User

            new_owner = User.objects.filter(id=owner_user_id).first()
        if new_owner is None or not Membership.objects.filter(org=et.org, user=new_owner, status="active").exists():
            raise ApiError(400, "not_a_member", "New owner must be an organization member.")
        et.owner_user = new_owner
        et.team = None
        target = f"user:{new_owner.id}"
    et.save(update_fields=["team", "owner_user", "updated_at"])
    audit(
        "event_type.updated",
        actor_id=request.auth.user_id, org_id=str(et.org_id),
        target_type="event_type", target_id=str(et.id),
        metadata={"transferred_to": target}, request=request,
    )
    return event_type_dict(et, detail=True)


# --------------------------------------------------------------------------------------
# availability
# --------------------------------------------------------------------------------------


def _can_touch_schedule(request, sched) -> bool:
    if _is_admin(request) or str(sched.user_id) == str(request.auth.user_id):
        return True
    if sched.org_id is None:
        return False
    from core.permissions import has_permission

    m = _membership(request, sched.org)
    return bool(m and has_permission(m.role, str(sched.org_id), "availability.manage_org"))


def _schedule_or_404(request, schedule_id):
    from apps.scheduling.models import AvailabilitySchedule

    sched = AvailabilitySchedule.objects.select_related("org").filter(id=schedule_id).first()
    if sched is None or not _can_touch_schedule(request, sched):
        raise ApiError(404, "not_found", "Availability schedule not found.")
    return sched


@csrf_exempt
def availability_route(request):
    handler = {"GET": availability_list, "POST": availability_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request)


@api_route(methods=("GET",), auth="user")
def availability_list(request):
    from apps.scheduling.models import AvailabilitySchedule

    user_id = request.GET.get("user_id")
    if user_id and user_id != request.auth.user_id:
        org = _resolve_org_slug(request)
        if org is None:
            raise ApiError(400, "missing_org", "org_slug is required to view another user's availability.")
        _require_org_perm(request, org, "availability.manage_org")
        qs = AvailabilitySchedule.objects.filter(user_id=user_id, org=org)
    else:
        qs = AvailabilitySchedule.objects.filter(user_id=request.auth.user_id)
    qs = qs.prefetch_related("rules", "overrides").order_by("-is_default", "-created_at")
    return {"items": [schedule_dict(s) for s in qs], "total": qs.count()}


@api_route(methods=("POST",), auth="user")
def availability_create(request):
    from apps.scheduling.models import AvailabilityRule, AvailabilitySchedule

    body = request.json
    user = _actor(request)
    org = _resolve_org_slug(request)
    if org is not None:
        _org_guard(request, org)
    rules = _parse_rules(body.get("rules"))
    is_default = bool(body.get("is_default"))
    with transaction.atomic():
        # clear the previous default FIRST — a partial-unique index allows
        # only one is_default schedule per user at any moment
        if is_default:
            AvailabilitySchedule.objects.filter(user=user).update(is_default=False)
        sched = AvailabilitySchedule.objects.create(
            user=user,
            org=org,
            name=str(body.get("name") or "Working hours"),
            timezone=str(body.get("timezone") or getattr(user, "timezone", None) or "UTC"),
            is_default=is_default,
        )
        AvailabilityRule.objects.bulk_create(
            [AvailabilityRule(schedule=sched, day_of_week=r["day_of_week"], start_time=r["start_time"], end_time=r["end_time"]) for r in rules]
        )
    return schedule_dict(sched), 201


@api_route(methods=("GET", "PATCH"), auth="user")
def availability_update(request, schedule_id):
    """GET returns the schedule (rules with start/end aliases, overrides and
    blocked_ranges included). PATCH replaces rules / overrides / blocked
    ranges when those keys are present in the body — replacement is
    transactional, absent keys leave existing rows untouched."""
    from apps.scheduling.models import AvailabilityOverride, AvailabilityRule, BlockedDate

    sched = _schedule_or_404(request, schedule_id)
    if request.method == "GET":
        return schedule_dict(sched)
    body = request.json
    rules = _parse_rules(body["rules"]) if "rules" in body else None
    overrides = _parse_override_rows(body["overrides"]) if "overrides" in body else None
    blocked = _parse_blocked_ranges(body["blocked_ranges"]) if "blocked_ranges" in body else None
    with transaction.atomic():
        if "name" in body and body["name"]:
            sched.name = str(body["name"])
        if "timezone" in body and body["timezone"]:
            sched.timezone = str(body["timezone"])
        if "is_default" in body:
            sched.is_default = bool(body["is_default"])
            if sched.is_default:
                type(sched).objects.filter(user=sched.user).exclude(id=sched.id).update(is_default=False)
        sched.save()
        if rules is not None:
            sched.rules.all().delete()
            AvailabilityRule.objects.bulk_create(
                [AvailabilityRule(schedule=sched, day_of_week=r["day_of_week"], start_time=r["start_time"], end_time=r["end_time"]) for r in rules]
            )
        if overrides is not None:
            sched.overrides.all().delete()
            AvailabilityOverride.objects.bulk_create(
                [AvailabilityOverride(schedule=sched, **row) for row in overrides]
            )
        if blocked is not None:
            BlockedDate.objects.filter(user=sched.user).delete()
            BlockedDate.objects.bulk_create([BlockedDate(user=sched.user, **row) for row in blocked])
    return schedule_dict(sched)


@api_route(methods=("POST",), auth="user")
def availability_set_default(request, schedule_id):
    sched = _schedule_or_404(request, schedule_id)
    with transaction.atomic():
        type(sched).objects.filter(user=sched.user).exclude(id=sched.id).update(is_default=False)
        sched.is_default = True
        sched.save(update_fields=["is_default", "updated_at"])
    return schedule_dict(sched)


@api_route(methods=("POST",), auth="user")
def availability_add_override(request, schedule_id):
    from apps.scheduling.models import AvailabilityOverride

    sched = _schedule_or_404(request, schedule_id)
    body = request.json
    try:
        d = date.fromisoformat(str(body.get("date") or "")[:10])
    except ValueError:
        raise ApiError(400, "invalid_date", "Field 'date' must be YYYY-MM-DD.") from None
    is_unavailable = bool(body.get("is_unavailable"))
    start = _parse_time(body["start_time"]) if body.get("start_time") else None
    end = _parse_time(body["end_time"]) if body.get("end_time") else None
    if not is_unavailable and (start is None or end is None):
        raise ApiError(400, "invalid_override", "Open overrides need start_time and end_time.")
    if start and end and start >= end:
        raise ApiError(400, "invalid_override", "start_time must be before end_time.")
    ov = AvailabilityOverride.objects.create(
        schedule=sched, date=d, start_time=start, end_time=end,
        is_unavailable=is_unavailable, reason=str(body.get("reason") or ""),
    )
    return {
        "id": ov.id, "schedule_id": str(sched.id), "date": ov.date.isoformat(),
        "start_time": ov.start_time.isoformat() if ov.start_time else None,
        "end_time": ov.end_time.isoformat() if ov.end_time else None,
        "is_unavailable": ov.is_unavailable, "reason": ov.reason,
    }, 201


@api_route(methods=("DELETE",), auth="user")
def availability_delete_override(request, override_id):
    from apps.scheduling.models import AvailabilityOverride

    ov = AvailabilityOverride.objects.select_related("schedule__org").filter(id=override_id).first()
    if ov is None or not _can_touch_schedule(request, ov.schedule):
        raise ApiError(404, "not_found", "Override not found.")
    ov.delete()
    return _no_content()


@csrf_exempt
def blocked_dates_route(request):
    handler = {"GET": blocked_dates_list, "POST": blocked_dates_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request)


@api_route(methods=("GET",), auth="user")
def blocked_dates_list(request):
    from apps.scheduling.models import BlockedDate

    qs = BlockedDate.objects.filter(user=request.auth.user_id).order_by("-start_at")
    return {"items": [blocked_date_dict(b) for b in qs], "total": qs.count()}


@api_route(methods=("POST",), auth="user")
def blocked_dates_create(request):
    from apps.scheduling.models import BlockedDate

    body = request.json
    start = _parse_dt(body.get("start_at"), "start_at")
    end = _parse_dt(body.get("end_at"), "end_at")
    if end <= start:
        raise ApiError(400, "invalid_range", "end_at must be after start_at.")
    row = BlockedDate.objects.create(
        user_id=request.auth.user_id, start_at=start, end_at=end, reason=str(body.get("reason") or "")
    )
    return blocked_date_dict(row), 201


@api_route(methods=("DELETE",), auth="user")
def blocked_date_delete(request, blocked_id):
    from apps.scheduling.models import BlockedDate

    row = BlockedDate.objects.filter(id=blocked_id, user_id=request.auth.user_id).first()
    if row is None and not _is_admin(request):
        raise ApiError(404, "not_found", "Blocked date not found.")
    if row is None:
        row = BlockedDate.objects.filter(id=blocked_id).first()
        if row is None:
            raise ApiError(404, "not_found", "Blocked date not found.")
    row.delete()
    return _no_content()


# --------------------------------------------------------------------------------------
# bookings — list/detail/state (Django ORM) + reschedule/cancel proxy (engine)
# --------------------------------------------------------------------------------------


def _booking_or_404(request, booking_id, *, member_perm: str | None = None):
    from apps.scheduling.models import Booking

    b = Booking.objects.select_related("event_type", "host_user", "org").filter(id=booking_id).first()
    if b is None:
        raise ApiError(404, "not_found", "Booking not found.")
    if _is_admin(request) or str(b.host_user_id) == str(request.auth.user_id):
        return b
    m = _membership(request, b.org)
    if m is None:
        raise ApiError(404, "not_found", "Booking not found.")
    if member_perm:
        from core.permissions import has_permission

        if not has_permission(m.role, str(b.org_id), member_perm):
            raise ApiError(403, "forbidden", f"Missing permission: {member_perm}")
    return b


def _scoped_booking_queryset(request):
    """Personal scope: caller is the host. Org scope (?org_slug=): perm
    bookings.view_all. Platform admins see everything."""
    from apps.scheduling.models import Booking

    org = _resolve_org_slug(request)
    if org is not None:
        _require_org_perm(request, org, "bookings.view_all")
        return Booking.objects.filter(org=org)
    if _is_admin(request):
        return Booking.objects.all()
    return Booking.objects.filter(host_user_id=request.auth.user_id)


@api_route(methods=("GET",), auth="user")
def bookings_list(request):
    qs = _booking_filters(request, _scoped_booking_queryset(request))
    qs = qs.select_related("event_type", "host_user", "org").order_by("-starts_at", "-created_at")
    return paginate(request, qs, booking_list_dict)


@api_route(methods=("GET",), auth="user")
def bookings_export(request):
    qs = _booking_filters(request, _scoped_booking_queryset(request))
    qs = qs.select_related("event_type", "host_user", "org").order_by("-starts_at")
    fmt = (request.GET.get("format") or "json").lower()
    if fmt == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="bookings.csv"'
        writer = csv.writer(response)
        writer.writerow(["id", "status", "event_type", "host_email", "attendee_name",
                         "attendee_email", "starts_at", "ends_at", "created_at"])
        for b in qs.iterator(chunk_size=500):
            writer.writerow([
                str(b.id), b.status, b.event_type.name, b.host_user.email,
                b.attendee_name, b.attendee_email,
                b.starts_at.isoformat(), b.ends_at.isoformat(), b.created_at.isoformat(),
            ])
        return response
    if fmt == "json":
        items = [booking_list_dict(b) for b in qs]
        return {"items": items, "total": len(items)}
    raise ApiError(400, "invalid_format", "format must be csv or json.")


@api_route(methods=("GET",), auth="user")
def booking_detail(request, booking_id):
    b = _booking_or_404(request, booking_id, member_perm="bookings.view_all")
    return booking_detail_dict(b)


@api_route(methods=("POST",), auth="user")
def booking_notes(request, booking_id):
    b = _booking_or_404(request, booking_id)
    if not _is_admin(request) and str(b.host_user_id) != str(request.auth.user_id):
        raise ApiError(403, "forbidden", "Only the host can edit internal notes.")
    if "internal_notes" not in request.json:
        raise ApiError(400, "missing_field", "Field 'internal_notes' is required.")
    b.internal_notes = str(request.json["internal_notes"] or "")
    b.save(update_fields=["internal_notes", "updated_at"])
    from apps.scheduling.models import BookingEvent

    BookingEvent.objects.create(
        booking=b, event_type="note_added", actor_user_id=request.auth.user_id,
        metadata={}, created_at=utcnow(),
    )
    audit(
        "booking.note",
        actor_id=request.auth.user_id, org_id=str(b.org_id),
        target_type="booking", target_id=str(b.id), request=request,
    )
    return {"id": str(b.id), "internal_notes": b.internal_notes}


def _booking_transition(request, booking_id, *, status, ts_field, event, webhook_event, audit_action=None):
    from apps.scheduling.models import BookingEvent

    b = _booking_or_404(request, booking_id, member_perm="bookings.manage_all")
    now = utcnow()
    setattr(b, ts_field, now)
    b.status = status
    b.save(update_fields=["status", ts_field, "updated_at"])
    BookingEvent.objects.create(
        booking=b, event_type=event, actor_user_id=request.auth.user_id, metadata={}, created_at=now,
    )
    _dispatch_webhook(b, webhook_event)
    if audit_action:
        audit(
            audit_action,
            actor_id=request.auth.user_id, org_id=str(b.org_id),
            target_type="booking", target_id=str(b.id),
            metadata={"status": status}, request=request,
        )
    return booking_detail_dict(b)


@api_route(methods=("POST",), auth="user")
def booking_complete(request, booking_id):
    return _booking_transition(
        request, booking_id, status="completed", ts_field="completed_at",
        event="completed", webhook_event="booking.completed", audit_action="booking.completed",
    )


@api_route(methods=("POST",), auth="user")
def booking_no_show(request, booking_id):
    return _booking_transition(
        request, booking_id, status="no_show", ts_field="no_show_at",
        event="no_show", webhook_event="booking.no_show", audit_action="booking.no_show",
    )


@api_route(methods=("POST",), auth="user")
def booking_approve(request, booking_id):
    return _booking_transition(
        request, booking_id, status="confirmed", ts_field="approved_at",
        event="confirmed", webhook_event="booking.confirmed",
    )


def _engine_proxy(request, booking_id: str, path_suffix: str):
    """Reschedule/cancel from the dashboard are proxied to the FastAPI engine
    with the caller's credentials — the engine owns slot re-validation."""
    from core.engine_client import engine_request

    return engine_request("POST", f"/bookings/{booking_id}/{path_suffix}", json_body=request.json, request=request)


@api_route(methods=("POST",), auth="user")
def booking_reschedule(request, booking_id):
    _booking_or_404(request, booking_id, member_perm="bookings.manage_all")
    if not request.json.get("new_start"):
        raise ApiError(400, "missing_field", "Field 'new_start' is required.")
    return _engine_proxy(request, booking_id, "reschedule")


@api_route(methods=("POST",), auth="user")
def booking_cancel(request, booking_id):
    _booking_or_404(request, booking_id, member_perm="bookings.manage_all")
    return _engine_proxy(request, booking_id, "cancel")


@api_route(methods=("POST",), auth="user")
def booking_reassign(request, booking_id):
    from apps.orgs.models import Membership
    from apps.scheduling.models import BookingEvent, Booking

    b = _booking_or_404(request, booking_id, member_perm="bookings.manage_all")
    host_user_id = request.json.get("host_user_id")
    if not host_user_id:
        raise ApiError(400, "missing_field", "Field 'host_user_id' is required.")
    if not Membership.objects.filter(org_id=b.org_id, user_id=host_user_id, status="active").exists():
        raise ApiError(400, "not_a_member", "New host must be an organization member.")
    conflict = Booking.objects.filter(
        host_user_id=host_user_id,
        status__in=ACTIVE_BOOKING_STATUSES,
        starts_at__lt=b.ends_at,
        ends_at__gt=b.starts_at,
    ).exclude(id=b.id).exists()
    if conflict:
        raise ApiError(409, "slot_taken", "The new host already has a booking in this slot.")
    b.host_user_id = host_user_id
    try:
        with transaction.atomic():
            b.save(update_fields=["host_user_id", "updated_at"])
    except IntegrityError:
        raise ApiError(409, "slot_taken", "The new host already has a booking in this slot.") from None
    BookingEvent.objects.create(
        booking=b, event_type="reassigned", actor_user_id=request.auth.user_id,
        metadata={"new_host_user_id": str(host_user_id)},
    )
    audit(
        "booking.reassigned",
        actor_id=request.auth.user_id, org_id=str(b.org_id),
        target_type="booking", target_id=str(b.id),
        metadata={"new_host_user_id": str(host_user_id)}, request=request,
    )
    return booking_detail_dict(b)


@api_route(methods=("POST",), auth="user")
def booking_resend_confirmation(request, booking_id):
    b = _booking_or_404(request, booking_id)
    if not _is_admin(request) and str(b.host_user_id) != str(request.auth.user_id):
        raise ApiError(403, "forbidden", "Only the host can resend the confirmation.")
    from apps.scheduling.services import send_booking_confirmation_email

    send_booking_confirmation_email(str(b.id))
    return {"queued": True, "booking_id": str(b.id)}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


@api_route(methods=("POST",), auth="user")
def booking_remove_attendee(request, booking_id):
    """Group bookings (capacity > 1): remove ONE attendee seat.

    Body: {"attendee_email": "…"} or {"attendee_id": "<seat booking id or
    BookingParticipant id>"}. Group seats are individual Booking rows sharing
    the slot (exclusive_slot=False); the matching row(s) are deleted inside a
    transaction, their resource reservations deactivated, and the outbox/
    audit trail record the removal. Single-attendee bookings are rejected with
    400 cannot_remove_last_attendee — cancel the booking instead; removing the
    last remaining seat of a group slot is rejected the same way.
    """
    from apps.scheduling.models import BookingParticipant

    b = _booking_or_404(request, booking_id, member_perm="bookings.manage_all")
    body = request.json
    email = str(body.get("attendee_email") or "").strip().lower()
    attendee_id = str(body.get("attendee_id") or "").strip()
    if not email and not attendee_id:
        raise ApiError(400, "missing_field", "Provide 'attendee_email' or 'attendee_id'.")
    if b.event_type.capacity <= 1:
        raise ApiError(400, "cannot_remove_last_attendee",
                       "Single-attendee booking: cancel the booking instead of removing its attendee.")

    slot_seats = Booking.objects.filter(
        org_id=b.org_id, event_type_id=b.event_type_id,
        starts_at=b.starts_at, ends_at=b.ends_at,
        status__in=ACTIVE_BOOKING_STATUSES,
    )
    if email:
        targets = list(slot_seats.filter(attendee_email__iexact=email))
    elif _is_uuid(attendee_id):
        targets = list(slot_seats.filter(id=attendee_id))
        if not targets:
            participant = BookingParticipant.objects.filter(id=attendee_id, booking_id__in=[s.id for s in slot_seats]).first()
            if participant:
                targets = [participant.booking]
    else:
        raise ApiError(400, "invalid_input", "Field 'attendee_id' must be a UUID.")
    if not targets:
        raise ApiError(404, "attendee_not_found", "No seat in this booking matches the given attendee.")

    remaining = slot_seats.exclude(id__in=[s.id for s in targets]).count()
    if remaining == 0:
        raise ApiError(400, "cannot_remove_last_attendee",
                       "Cannot remove the last remaining seat of this slot — cancel the booking instead.")

    removed = [{"attendee_email": s.attendee_email, "attendee_name": s.attendee_name} for s in targets]
    with transaction.atomic():
        for seat in targets:
            seat.resource_reservations.update(is_active=False)
        _dispatch_webhook(b, "booking.attendee_removed", {"removed": removed})
        Booking.objects.filter(id__in=[s.id for s in targets]).delete()
    if Booking.objects.filter(id=b.id).exists():  # trail row only when this seat survived
        BookingEvent.objects.create(
            booking=b, event_type="attendee_removed", actor_user_id=request.auth.user_id,
            metadata={"removed": removed}, created_at=utcnow(),
        )
    audit(
        "booking.attendee_removed",
        actor_id=request.auth.user_id, org_id=str(b.org_id),
        target_type="booking", target_id=str(b.id),
        metadata={"removed": removed}, request=request,
    )
    return {"removed": removed, "seats_left": remaining}


@api_route(methods=("GET",), auth="user")
def booking_ics_download(request, booking_id):
    """ICS export uses the SAME permission as viewing the booking: the host,
    platform admins, and org members holding bookings.view_all (anti-enumeration:
    non-members get 404)."""
    b = _booking_or_404(request, booking_id, member_perm="bookings.view_all")
    host = b.host_user
    cancelled = b.status in ("cancelled", "no_show")
    ics = booking_ics(
        uid=f"{b.id}@aetherschedule",
        title=b.event_type.name,
        starts_at=b.starts_at,
        ends_at=b.ends_at,
        organizer_name=host.display_name or host.full_name or host.email,
        organizer_email=host.email,
        attendee_name=b.attendee_name,
        attendee_email=b.attendee_email,
        location=b.location_value or b.location_type,
        description=f"{b.event_type.name} with {host.display_name or host.email}",
        status="CANCELLED" if cancelled else "CONFIRMED",
    )
    response = HttpResponse(ics, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="booking-{b.id}.ics"'
    return response


# --------------------------------------------------------------------------------------
# calendar
# --------------------------------------------------------------------------------------


def _parse_calendar_range(request):
    now = utcnow()
    month = request.GET.get("month")
    week = request.GET.get("week")
    day = request.GET.get("day")
    try:
        if month:
            m = re.match(r"^(\d{4})-(\d{1,2})$", month)
            if not m:
                raise ValueError
            y, mo = int(m.group(1)), int(m.group(2))
            start = datetime(y, mo, 1, tzinfo=UTC)
            last = _cal.monthrange(y, mo)[1]
            end = datetime(y, mo, last, tzinfo=UTC) + timedelta(days=1)
        elif week:
            m = re.match(r"^(\d{4})-W(\d{1,2})$", week)
            if not m:
                raise ValueError
            monday = date.fromisocalendar(int(m.group(1)), int(m.group(2)), 1)
            start = datetime(monday.year, monday.month, monday.day, tzinfo=UTC)
            end = start + timedelta(days=7)
        elif day:
            d = date.fromisoformat(day[:10])
            start = datetime(d.year, d.month, d.day, tzinfo=UTC)
            end = start + timedelta(days=1)
        else:
            start = datetime(now.year, now.month, 1, tzinfo=UTC)
            last = _cal.monthrange(now.year, now.month)[1]
            end = datetime(now.year, now.month, last, tzinfo=UTC) + timedelta(days=1)
    except ValueError:
        raise ApiError(400, "invalid_range", "month must be YYYY-MM, week YYYY-Www, day YYYY-MM-DD.") from None
    return start, end


@api_route(methods=("GET",), auth="user")
def calendar_view(request):
    from apps.scheduling.models import BlockedDate, Booking
    from apps.orgs.models import Team

    org = _resolve_org_slug(request)
    if org is not None:
        m = _org_guard(request, org)
        qs = Booking.objects.filter(org=org)
        team_slug = request.GET.get("team_slug")
        if team_slug:
            team = Team.objects.filter(org=org, slug=team_slug, deleted_at__isnull=True).first()
            if not team:
                raise ApiError(404, "not_found", "Team not found.")
            qs = qs.filter(host_user_id__in=team.memberships.values_list("user_id", flat=True))
        # 4.1: the org-wide calendar (titles, hosts, times of every org booking)
        # requires bookings.view_all; plain members see only bookings they host.
        if not _is_admin(request) and m is not None:
            from core.permissions import has_permission

            if not has_permission(m.role, str(org.id), "bookings.view_all"):
                qs = qs.filter(host_user_id=request.auth.user_id)
    else:
        qs = Booking.objects.filter(host_user_id=request.auth.user_id)

    start, end = _parse_calendar_range(request)
    qs = (
        qs.filter(starts_at__lt=end, ends_at__gt=start)
        .exclude(status="cancelled")
        .select_related("event_type", "host_user")
        .order_by("starts_at")
    )
    bookings = [
        {
            "id": str(b.id),
            "title": b.event_type.name,
            "color": b.event_type.color,
            "starts_at": b.starts_at.isoformat(),
            "ends_at": b.ends_at.isoformat(),
            "status": b.status,
            "host_id": str(b.host_user_id),
            "host": {
                "id": str(b.host_user_id),
                "name": b.host_user.display_name or b.host_user.full_name or b.host_user.email,
            },
        }
        for b in qs
    ]
    blocked = [
        blocked_date_dict(bd)
        for bd in BlockedDate.objects.filter(
            user_id=request.auth.user_id, start_at__lt=end, end_at__gt=start
        ).order_by("start_at")
    ]
    return {
        "range": {"start": start.isoformat(), "end": end.isoformat()},
        "bookings": bookings,
        "blocked_dates": blocked,
    }


# --------------------------------------------------------------------------------------
# waitlist (host view)
# --------------------------------------------------------------------------------------


def _waitlist_accessible(request, entry) -> bool:
    if _is_admin(request):
        return True
    if str(entry.host_user_id or "") == str(request.auth.user_id) or str(entry.event_type.owner_user_id or "") == str(request.auth.user_id):
        return True
    m = _membership(request, entry.org)
    if not m:
        return False
    from core.permissions import has_permission

    return has_permission(m.role, str(entry.org_id), "bookings.view_all")


@api_route(methods=("GET",), auth="user")
def waitlist_list(request):
    from apps.scheduling.models import EventType, WaitlistEntry

    qs = WaitlistEntry.objects.select_related("event_type", "host_user", "org")
    event_type_id = request.GET.get("event_type_id")
    if event_type_id:
        et = EventType.objects.select_related("org").filter(id=event_type_id).first()
        if et is None:
            raise ApiError(404, "not_found", "Event type not found.")
        if not _is_admin(request) and str(et.owner_user_id or "") != str(request.auth.user_id):
            _require_org_perm(request, et.org, "bookings.view_all")
        qs = qs.filter(event_type=et)
    else:
        org = _resolve_org_slug(request)
        if org is not None:
            _require_org_perm(request, org, "bookings.view_all")
            qs = qs.filter(org=org)
        else:
            qs = qs.filter(Q(host_user_id=request.auth.user_id) | Q(event_type__owner_user_id=request.auth.user_id))
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    qs = qs.order_by("-priority", "created_at")
    return paginate(request, qs, waitlist_dict)


@api_route(methods=("DELETE",), auth="user")
def waitlist_delete(request, entry_id):
    from apps.scheduling.models import WaitlistEntry

    entry = WaitlistEntry.objects.select_related("event_type", "org").filter(id=entry_id).first()
    if entry is None or not _waitlist_accessible(request, entry):
        raise ApiError(404, "not_found", "Waitlist entry not found.")
    entry.delete()
    return _no_content()


@api_route(methods=("POST",), auth="user")
def waitlist_promote(request, entry_id):
    """Promote THIS waitlist entry (the one addressed by the URL) with an
    expiring offer. The entry must belong to the caller's scope (host/org) and
    still be waiting."""
    from apps.scheduling.models import WaitlistEntry
    from apps.scheduling.services import promote_waitlist_entry, waitlist_enabled

    entry = WaitlistEntry.objects.select_related("event_type", "org").filter(id=entry_id).first()
    if entry is None or not _waitlist_accessible(request, entry):
        raise ApiError(404, "not_found", "Waitlist entry not found.")
    if entry.status != "waiting":
        raise ApiError(409, "not_promotable", f"Entry is {entry.status}; only waiting entries can be promoted.")
    if not waitlist_enabled():
        raise ApiError(409, "not_promotable", "The waitlist feature flag is disabled.")
    return promote_waitlist_entry(entry, None)


# --------------------------------------------------------------------------------------
# series
# --------------------------------------------------------------------------------------


@api_route(methods=("POST",), auth="user")
def booking_make_series(request, booking_id):
    from apps.scheduling.models import BookingSeries, Booking

    b = _booking_or_404(request, booking_id)
    if not _is_admin(request) and str(b.host_user_id) != str(request.auth.user_id):
        raise ApiError(403, "forbidden", "Only the host can turn a booking into a series.")
    rrule = str(request.json.get("rrule") or "").strip()
    if not rrule.upper().startswith("FREQ="):
        raise ApiError(400, "invalid_rrule", "Field 'rrule' must look like 'FREQ=WEEKLY;COUNT=12'.")
    count = request.json.get("count")
    if count is not None and (not isinstance(count, int) or count < 1):
        raise ApiError(400, "invalid_rrule", "count must be a positive integer.")

    anchor_utc = b.starts_at.astimezone(UTC)
    horizon = anchor_utc + timedelta(days=180)
    from dateutil.rrule import rrulestr

    # NOTE: dateutil treats a Z-suffixed DTSTART as *local* time (tzlocal), so
    # we feed a naive DTSTART in UTC wall-time and attach UTC to occurrences —
    # making occurrence instants deterministic regardless of server TZ.
    anchor_naive = datetime(anchor_utc.year, anchor_utc.month, anchor_utc.day, anchor_utc.hour, anchor_utc.minute, anchor_utc.second)
    horizon_naive = datetime(horizon.year, horizon.month, horizon.day, horizon.hour, horizon.minute, horizon.second)
    try:
        rule = rrulestr(f"DTSTART:{anchor_utc.strftime('%Y%m%dT%H%M%S')}\nRRULE:{rrule}")
        occurrences = rule.between(anchor_naive, horizon_naive, inc=True)
    except Exception:
        raise ApiError(400, "invalid_rrule", "Field 'rrule' could not be parsed.") from None

    with transaction.atomic():
        series = BookingSeries.objects.create(
            org=b.org, event_type=b.event_type, host_user=b.host_user, rrule=rrule,
            duration_minutes=b.duration_minutes, starts_at=b.starts_at,
            timezone=b.attendee_timezone or "UTC",
            attendee_name=b.attendee_name, attendee_email=b.attendee_email, status="active",
        )
        b.series = series
        b.save(update_fields=["series", "updated_at"])
        created = 0
        duration = timedelta(minutes=b.duration_minutes)
        for occ in occurrences:
            occ_aware = occ.replace(tzinfo=UTC)
            if occ_aware <= b.starts_at:
                continue  # the anchor booking itself is instance #1
            if count is not None and created >= count:
                break
            try:
                with transaction.atomic():
                    Booking.objects.create(
                        org=b.org, event_type=b.event_type, host_user=b.host_user, series=series,
                        starts_at=occ_aware, ends_at=occ_aware + duration,
                        duration_minutes=b.duration_minutes, exclusive_slot=b.exclusive_slot,
                        status="confirmed", location_type=b.location_type,
                        location_value=b.location_value,
                        attendee_name=b.attendee_name, attendee_email=b.attendee_email,
                    )
                created += 1
            except IntegrityError:
                continue  # conflicting occurrence -> exception instance, skipped silently
    data = series_dict(series)
    data["instances_created"] = created
    return data, 201


@api_route(methods=("GET",), auth="user")
def series_list(request):
    from apps.scheduling.models import BookingSeries

    org = _resolve_org_slug(request)
    if org is not None:
        _org_guard(request, org)
        qs = BookingSeries.objects.filter(org=org)
    else:
        qs = BookingSeries.objects.filter(host_user_id=request.auth.user_id)
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    qs = qs.select_related("event_type", "host_user").order_by("-created_at")
    return paginate(request, qs, series_dict)


@api_route(methods=("DELETE",), auth="user")
def series_delete(request, series_id):
    from apps.scheduling.models import BookingSeries

    s = BookingSeries.objects.filter(id=series_id).first()
    if s is None:
        raise ApiError(404, "not_found", "Series not found.")
    if not _is_admin(request) and str(s.host_user_id or "") != str(request.auth.user_id):
        m = _membership(request, s.org)
        if m is None:
            raise ApiError(404, "not_found", "Series not found.")
        from core.permissions import has_permission

        if not has_permission(m.role, str(s.org_id), "bookings.manage_all"):
            raise ApiError(403, "forbidden", "Missing permission: bookings.manage_all")
    s.status = "cancelled"
    s.save(update_fields=["status", "updated_at"])
    s.instances.filter(starts_at__gt=utcnow(), status__in=ACTIVE_BOOKING_STATUSES).update(status="cancelled")
    return _no_content()


# --------------------------------------------------------------------------------------
# routing forms
# --------------------------------------------------------------------------------------


def _validate_routing_targets(request, org, rules, default_event_type_id) -> None:
    from apps.scheduling.models import EventType

    ids: set[str] = set()
    if isinstance(rules, list):
        for r in rules:
            if isinstance(r, dict):
                target = r.get("then") or r.get("event_type_id")
                if target:
                    ids.add(str(target))
    if default_event_type_id:
        ids.add(str(default_event_type_id))
    if not ids:
        return
    valid = {
        str(pk)
        for pk in EventType.objects.filter(org=org, id__in=ids).values_list("id", flat=True)
    }
    unknown = [i for i in ids if i not in valid]
    if unknown:
        raise ApiError(400, "invalid_event_type", f"Rules reference event types outside this org: {', '.join(unknown)}")


def _unique_routing_slug(org, base: str, exclude_id=None) -> str:
    base = slugify(base)
    candidate, n = base, 1
    qs = RoutingForm.objects.filter(org=org, deleted_at__isnull=True)
    if exclude_id:
        qs = qs.exclude(id=exclude_id)
    while qs.filter(slug=candidate).exists():
        n += 1
        candidate = f"{base}-{n}"
    return candidate


@org_scoped(methods=("GET",), perm="event_types.manage")
def routing_forms_list(request, org_slug=None):
    qs = RoutingForm.objects.filter(org=request.org, deleted_at__isnull=True).order_by("-created_at")
    return paginate(request, qs, routing_form_dict)


@org_scoped(methods=("POST",), perm="event_types.manage")
def routing_forms_create(request, org_slug=None):
    body = request.json
    org = request.org
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    rules = body.get("rules") or []
    if not isinstance(rules, list):
        raise ApiError(400, "invalid_rules", "Field 'rules' must be a list.")
    questions = _validate_questions_or_400(body.get("questions"))
    default_et = body.get("default_event_type_id")
    _validate_routing_targets(request, org, rules, default_et)
    slug = body.get("slug")
    if slug:
        if RoutingForm.objects.filter(org=org, slug=slugify(slug), deleted_at__isnull=True).exists():
            raise ApiError(409, "form_slug_exists", "A routing form with this slug already exists.")
        slug = slugify(slug)
    else:
        slug = _unique_routing_slug(org, name)
    form = RoutingForm.objects.create(
        org=org, name=name, slug=slug, questions=questions, rules=rules,
        default_event_type_id=default_et or None,
        is_active=bool(body.get("is_active", True)),
    )
    audit(
        "routing_form.created",
        actor_id=request.auth.user_id, org_id=str(org.id),
        target_type="routing_form", target_id=str(form.id),
        metadata={"slug": form.slug}, request=request,
    )
    return routing_form_dict(form), 201


@csrf_exempt
def routing_forms_route(request):
    handler = {"GET": routing_forms_list, "POST": routing_forms_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request)


def _routing_form_or_404(request, form_id):
    form = RoutingForm.objects.select_related("org").filter(id=form_id, deleted_at__isnull=True).first()
    if form is None:
        raise ApiError(404, "not_found", "Routing form not found.")
    if _is_admin(request):
        return form
    m = _membership(request, form.org)
    if m is None:
        raise ApiError(404, "not_found", "Routing form not found.")
    return form


@csrf_exempt
def routing_form_detail_route(request, form_id):
    handler = {"PATCH": routing_form_update, "DELETE": routing_form_delete}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, form_id=form_id)


@api_route(methods=("PATCH",), auth="user")
def routing_form_update(request, form_id):
    form = _routing_form_or_404(request, form_id)
    _require_org_perm(request, form.org, "event_types.manage")
    body = request.json
    changed = []
    if "name" in body and body["name"]:
        form.name = str(body["name"])
        changed.append("name")
    if "questions" in body:
        form.questions = _validate_questions_or_400(body.get("questions"))
        changed.append("questions")
    if "rules" in body:
        if not isinstance(body["rules"], list):
            raise ApiError(400, "invalid_rules", "Field 'rules' must be a list.")
        _validate_routing_targets(request, form.org, body["rules"], None)
        form.rules = body["rules"]
        changed.append("rules")
    if "default_event_type_id" in body:
        _validate_routing_targets(request, form.org, [], body.get("default_event_type_id"))
        form.default_event_type_id = body.get("default_event_type_id") or None
        changed.append("default_event_type_id")
    if "is_active" in body:
        form.is_active = bool(body["is_active"])
        changed.append("is_active")
    if "slug" in body and body["slug"]:
        new_slug = slugify(body["slug"])
        if RoutingForm.objects.filter(org=form.org, slug=new_slug, deleted_at__isnull=True).exclude(id=form.id).exists():
            raise ApiError(409, "form_slug_exists", "A routing form with this slug already exists.")
        form.slug = new_slug
        changed.append("slug")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    form.save()
    audit(
        "routing_form.updated",
        actor_id=request.auth.user_id, org_id=str(form.org_id),
        target_type="routing_form", target_id=str(form.id),
        metadata={"fields": changed}, request=request,
    )
    return routing_form_dict(form)


@api_route(methods=("DELETE",), auth="user")
def routing_form_delete(request, form_id):
    form = _routing_form_or_404(request, form_id)
    _require_org_perm(request, form.org, "event_types.manage")
    form.deleted_at = utcnow()
    form.save(update_fields=["deleted_at", "updated_at"])
    audit(
        "routing_form.deleted",
        actor_id=request.auth.user_id, org_id=str(form.org_id),
        target_type="routing_form", target_id=str(form.id), request=request,
    )
    return _no_content()


# --------------------------------------------------------------------------------------
# customers (org-scoped, derived from bookings)
# --------------------------------------------------------------------------------------


@org_scoped(methods=("GET",), perm="bookings.view_all")
def customers_list(request, org_slug=None):
    from apps.scheduling.models import Booking

    qs = Booking.objects.filter(org=request.org)
    q = request.GET.get("q")
    if q:
        qs = qs.filter(Q(attendee_email__icontains=q) | Q(attendee_name__icontains=q))
    agg = (
        qs.values("attendee_email")
        .annotate(
            bookings_count=Count("id"),
            no_shows_count=Count("id", filter=Q(status="no_show")),
            last_booking_at=Max("starts_at"),
        )
        .order_by("attendee_email")
    )
    latest_names = {
        email: name
        for email, name in qs.order_by("attendee_email", "-created_at")
        .distinct("attendee_email")
        .values_list("attendee_email", "attendee_name")
    }

    def customer_dict(row) -> dict:
        email = row["attendee_email"]
        return {
            "email": email,
            "name": latest_names.get(email),
            "bookings_count": row["bookings_count"],
            "no_shows_count": row["no_shows_count"],
            "last_booking_at": row["last_booking_at"].isoformat() if row["last_booking_at"] else None,
        }

    return paginate(request, agg, customer_dict)


@org_scoped(methods=("GET",), perm="bookings.view_all")
def customer_detail(request, org_slug=None, email=None):
    from apps.scheduling.models import Booking

    qs = (
        Booking.objects.filter(org=request.org, attendee_email=email)
        .select_related("event_type", "host_user", "org")
        .order_by("-starts_at")
    )
    return paginate(request, qs, booking_list_dict)


# --------------------------------------------------------------------------------------
# resources
# --------------------------------------------------------------------------------------


@org_scoped(methods=("GET",), perm="resources.view")
def resources_list(request, org_slug=None):
    qs = Resource.objects.filter(org=request.org, deleted_at__isnull=True).prefetch_related("rules").order_by("name")
    return paginate(request, qs, resource_dict)


@org_scoped(methods=("POST",), perm="resources.manage")
def resources_create(request, org_slug=None):
    from core.audit import audit as _audit

    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "Field 'name' is required.")
    rtype = body.get("type") or "room"
    if rtype not in RESOURCE_TYPES:
        raise ApiError(400, "invalid_type", f"type must be one of: {', '.join(RESOURCE_TYPES)}")
    from core.entitlements import enforce_limit

    enforce_limit(request.org, "max_resources", Resource.objects.filter(org=request.org, deleted_at__isnull=True).count(), "resources")
    capacity = body.get("capacity", 1)
    try:
        capacity = max(1, int(capacity))
    except (TypeError, ValueError):
        raise ApiError(400, "invalid_field", "Field 'capacity' must be an integer.") from None
    res = Resource.objects.create(
        org=request.org, name=name, type=rtype,
        description=str(body.get("description") or ""),
        capacity=capacity, timezone=str(body.get("timezone") or "UTC"),
    )
    _audit(
        "resource.created",
        actor_id=request.auth.user_id, org_id=str(request.org.id),
        target_type="resource", target_id=str(res.id),
        metadata={"name": res.name}, request=request,
    )
    return resource_dict(res), 201


@csrf_exempt
def resources_route(request):
    handler = {"GET": resources_list, "POST": resources_create}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request)


def _resource_or_404(request, resource_id, perm: str = "resources.manage"):
    res = Resource.objects.select_related("org").filter(id=resource_id).first()
    if res is None:
        raise ApiError(404, "not_found", "Resource not found.")
    if _is_admin(request):
        return res
    m = _membership(request, res.org)
    if m is None:
        raise ApiError(404, "not_found", "Resource not found.")
    from core.permissions import has_permission

    if not has_permission(m.role, str(res.org_id), perm):
        raise ApiError(403, "forbidden", f"Missing permission: {perm}")
    return res


@csrf_exempt
def resource_detail_route(request, resource_id):
    handler = {"PATCH": resource_update, "DELETE": resource_delete}.get(request.method)
    if not handler:
        return error_response(405, "method_not_allowed", f"{request.method} not allowed here")
    return handler(request, resource_id=resource_id)


@api_route(methods=("PATCH",), auth="user")
def resource_update(request, resource_id):
    from core.audit import audit as _audit

    res = _resource_or_404(request, resource_id)
    changed = []
    for field in ("name", "type", "description", "timezone", "status"):
        if field in request.json:
            value = request.json[field]
            if field == "type" and value not in RESOURCE_TYPES:
                raise ApiError(400, "invalid_type", f"type must be one of: {', '.join(RESOURCE_TYPES)}")
            setattr(res, field, value if value is not None else getattr(res, field))
            changed.append(field)
    if "capacity" in request.json:
        try:
            res.capacity = max(1, int(request.json["capacity"]))
        except (TypeError, ValueError):
            raise ApiError(400, "invalid_field", "Field 'capacity' must be an integer.") from None
        changed.append("capacity")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    res.save()
    _audit(
        "resource.updated",
        actor_id=request.auth.user_id, org_id=str(res.org_id),
        target_type="resource", target_id=str(res.id),
        metadata={"fields": changed}, request=request,
    )
    return resource_dict(res)


@api_route(methods=("DELETE",), auth="user")
def resource_delete(request, resource_id):
    from core.audit import audit as _audit

    res = _resource_or_404(request, resource_id)
    res.deleted_at = utcnow()
    res.save(update_fields=["deleted_at", "updated_at"])
    _audit(
        "resource.deleted",
        actor_id=request.auth.user_id, org_id=str(res.org_id),
        target_type="resource", target_id=str(res.id), request=request,
    )
    return _no_content()


@api_route(methods=("GET", "PUT"), auth="user")
def resource_availability(request, resource_id):
    from apps.scheduling.models import ResourceAvailabilityRule

    res = _resource_or_404(request, resource_id)
    if request.method == "GET":
        return {
            "resource_id": str(res.id),
            "rules": [
                {
                    "id": r.id,
                    "day_of_week": r.day_of_week,
                    "start_time": r.start_time.isoformat(),
                    "end_time": r.end_time.isoformat(),
                }
                for r in res.rules.all().order_by("day_of_week", "start_time")
            ],
        }
    rules = _parse_rules(request.json.get("rules"))
    with transaction.atomic():
        res.rules.all().delete()
        ResourceAvailabilityRule.objects.bulk_create(
            [ResourceAvailabilityRule(resource=res, day_of_week=r["day_of_week"], start_time=r["start_time"], end_time=r["end_time"]) for r in rules]
        )
    return {
        "resource_id": str(res.id),
        "rules": [
            {"day_of_week": r.day_of_week, "start_time": r.start_time.isoformat(), "end_time": r.end_time.isoformat()}
            for r in res.rules.all().order_by("day_of_week", "start_time")
        ],
    }


@api_route(methods=("POST",), auth="user")
def resource_add_override(request, resource_id):
    from apps.scheduling.models import ResourceAvailabilityOverride

    res = _resource_or_404(request, resource_id)
    body = request.json
    try:
        d = date.fromisoformat(str(body.get("date") or "")[:10])
    except ValueError:
        raise ApiError(400, "invalid_date", "Field 'date' must be YYYY-MM-DD.") from None
    start = _parse_time(body["start_time"]) if body.get("start_time") else None
    end = _parse_time(body["end_time"]) if body.get("end_time") else None
    ov = ResourceAvailabilityOverride.objects.create(
        resource=res, date=d, start_time=start, end_time=end,
        is_unavailable=bool(body.get("is_unavailable", True)),
    )
    return {
        "id": ov.id, "resource_id": str(res.id), "date": ov.date.isoformat(),
        "start_time": ov.start_time.isoformat() if ov.start_time else None,
        "end_time": ov.end_time.isoformat() if ov.end_time else None,
        "is_unavailable": ov.is_unavailable,
    }, 201


@api_route(methods=("GET",), auth="user")
def resource_reservations(request, resource_id):
    from apps.scheduling.models import BookingResource

    res = _resource_or_404(request, resource_id, perm="resources.view")
    rows = (
        BookingResource.objects.filter(
            resource=res, is_active=True,
            booking__starts_at__gte=utcnow(), booking__status__in=ACTIVE_BOOKING_STATUSES,
        )
        .select_related("booking", "booking__event_type")
        .order_by("time_range")
    )
    items = [
        {
            "id": r.id,
            "booking_id": str(r.booking_id),
            "resource_id": str(res.id),
            "starts_at": (r.time_range.lower.isoformat() if r.time_range and r.time_range.lower else r.booking.starts_at.isoformat()),
            "ends_at": (r.time_range.upper.isoformat() if r.time_range and r.time_range.upper else r.booking.ends_at.isoformat()),
            "status": r.booking.status,
            "attendee_name": r.booking.attendee_name,
            "attendee_email": r.booking.attendee_email,
        }
        for r in rows
    ]
    return {"items": items, "total": len(items)}


# --------------------------------------------------------------------------------------
# (imports for models/audit live at the top of the module)
# --------------------------------------------------------------------------------------
