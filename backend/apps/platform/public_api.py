"""Public (unauthenticated) endpoints — no auth, minimal data exposure.

Safety rules enforced here:
  * avatar serving resolves strictly inside settings.UPLOADS_DIR/avatars;
  * booking ICS requires a valid management token (core.securetokens);
  * the calendar feed is keyed by the user's private uuid token;
  * the booking page only exposes public event types of active orgs;
  * analytics event capture accepts short lowercase identifiers only
    (^[a-z_]{2,64}$ — bounded, parseable writes).

URL wiring:
  * ``public_urlpatterns`` — the /api/v1/public/* API surface, included by
    apps.platform.urls (mounted under /api/v1/ by config.urls);
  * avatar serving and the calendar feed are mounted at the SITE ROOT by
    core/public_urls.py (booking pages link /uploads/avatars/<file>, external
    calendar apps subscribe to /feeds/<token>.ics — neither lives under /api/v1).
"""
from __future__ import annotations

import re
from datetime import timedelta

from django.conf import settings
from django.http import FileResponse, HttpResponse
from django.urls import path

from aether_shared.ics import booking_ics, feed_ics
from aether_shared.utils import utcnow

from core.api import ApiError, api_route
from core.securetokens import verify_management_token

LOCALES = ["en", "zh-hans", "es", "fr", "de", "ja"]
EVENT_TYPE_RE = re.compile(r"^[a-z_]{2,64}$")


def _no_content() -> HttpResponse:
    return HttpResponse(status=204)


# --------------------------------------------------------------------------------------
# site content
# --------------------------------------------------------------------------------------


@api_route(methods=("GET",), auth="public")
def public_site(request):
    from apps.orgs.models import Organization
    from apps.platform.models import CmsTestimonial
    from apps.platform.services.settings_service import all_settings

    s = all_settings()
    payload = {
        "site_name": s.get("site_name") or "AetherSchedule",
        "logo": s.get("site_logo"),
        "favicon": s.get("site_favicon"),
        "support_email": s.get("support_email"),
        "registration_open": bool(s.get("registration_open", True)),
        "banner": s.get("announcement_banner") or {"enabled": False, "message": ""},
        "default_locale": s.get("default_locale", "en"),
        "locales": LOCALES,
        "testimonials": [
            {"author": t.author, "org_name": t.org_name, "body": t.body}
            for t in CmsTestimonial.objects.filter(is_published=True)
        ],
    }

    host = request.GET.get("host")
    if host:
        org = Organization.objects.filter(
            custom_domain=host.strip().lower(), status="active"
        ).first()
        if org:
            payload["org"] = {
                "name": org.name,
                "slug": org.slug,
                "logo": org.logo,
                "favicon": org.favicon,
                "primary_color": org.primary_color,
                "secondary_color": org.secondary_color,
                "default_locale": org.default_locale,
                "default_timezone": org.default_timezone,
            }
    return payload


@api_route(methods=("GET",), auth="public")
def public_legal(request, slug):
    from apps.platform.models import LegalPage

    page = LegalPage.objects.filter(slug=slug).first()
    if not page:
        raise ApiError(404, "not_found", "Legal page not found.")
    return {"slug": page.slug, "title": page.title, "body_md": page.body_md,
            "updated_at": page.updated_at.isoformat()}


# --------------------------------------------------------------------------------------
# analytics event capture
# --------------------------------------------------------------------------------------


@api_route(methods=("POST",), auth="public", rate="120/60")
def public_analytics_event(request):
    from apps.orgs.models import Organization
    from apps.platform.models import AnalyticsEvent

    event_type = request.json.get("event_type")
    if not isinstance(event_type, str) or not EVENT_TYPE_RE.match(event_type):
        raise ApiError(400, "invalid_event_type",
                       "event_type must match ^[a-z_]{2,64}$ (lowercase letters and underscores).")

    org = None
    org_slug = request.json.get("org_slug")
    if org_slug:
        org = Organization.objects.filter(slug=str(org_slug), status="active").first()
        if not org:
            raise ApiError(404, "not_found", "Organization not found.")

    properties = request.json.get("properties")
    if properties is not None and not isinstance(properties, dict):
        raise ApiError(400, "invalid_properties", "properties must be an object.")
    properties = dict(properties or {})

    # optional related event type (no dedicated column — rides in properties)
    event_type_id = request.json.get("event_type_id")
    if event_type_id is not None:
        if not isinstance(event_type_id, str) or not event_type_id.strip() or len(event_type_id) > 64:
            raise ApiError(400, "invalid_event_type_id", "event_type_id must be a string of at most 64 chars.")
        properties["event_type_id"] = event_type_id

    ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META.get("REMOTE_ADDR", "")) or None
    user_agent = request.META.get("HTTP_USER_AGENT") or ""

    AnalyticsEvent.objects.create(
        org=org,
        event_type=event_type,
        properties=properties,
        ip=ip or None,
        user_agent=user_agent[:400],
    )
    return _no_content()


# --------------------------------------------------------------------------------------
# public booking pages
# --------------------------------------------------------------------------------------


def _public_event_type_dict(e) -> dict:
    return {
        "id": str(e.id),
        "slug": e.slug,
        "name": e.name,
        "description": e.description,
        "duration_minutes": e.duration_minutes,
        "duration_options": e.effective_durations,
        "color": e.color,
        "location_type": e.location_type,
    }


def _booking_page_payload(org, host_user, event_types, members=None) -> dict:
    avatar_url = f"/uploads/avatars/{host_user.avatar}" if host_user.avatar else None
    payload = {
        "org": {
            "name": org.name,
            "slug": org.slug,
            "logo": org.logo,
            "primary_color": org.primary_color,
            "secondary_color": org.secondary_color,
        },
        "host": {
            "name": host_user.name_for_display,
            "full_name": host_user.full_name,
            "avatar_url": avatar_url,
            "timezone": host_user.timezone,
            "bio": host_user.bio,
            "job_title": host_user.job_title,
        },
        "event_types": [_public_event_type_dict(e) for e in event_types],
    }
    if members is not None:
        payload["members"] = members
    return payload


@api_route(methods=("GET",), auth="public")
def public_booking_page_org(request, org_slug):
    """GET /api/v1/public/booking-page/<org_slug> — org-level booking page.

    The SPA and widget call /api/v1/public/booking-page/{org} to render an
    org's public surface: org profile plus every public, active event type
    across the org (no host filter). Host fields mirror the per-user payload,
    filled from the org owner (or the first active member as fallback), and a
    members[] list is included like the team page."""
    from apps.accounts.models import User
    from apps.orgs.models import Membership, Organization
    from apps.scheduling.models import EventType

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Booking page not found.")
    host = org.owner or User.objects.filter(
        id__in=Membership.objects.filter(org=org, status="active").values("user_id"), is_active=True
    ).order_by("id").first()
    if not host:
        raise ApiError(404, "not_found", "Booking page not found.")
    event_types = EventType.objects.filter(
        org=org, visibility="public", status="active", deleted_at__isnull=True
    ).order_by("name")
    members = [m.user.name_for_display for m in
               Membership.objects.filter(org=org, status="active").select_related("user").order_by("joined_at")]
    return _booking_page_payload(org, host, event_types, members=members)


@api_route(methods=("GET",), auth="public")
def public_booking_page_user(request, org_slug, user_slug):
    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.scheduling.models import EventType

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Booking page not found.")
    host = User.objects.filter(public_slug=user_slug, is_active=True).first()
    if not host:
        raise ApiError(404, "not_found", "Booking page not found.")
    # 4.1: the host must actually belong to this org — previously any active
    # user's profile (name/bio/avatar) could be rendered under an arbitrary
    # valid org slug by pairing their public_slug with that org.
    from apps.orgs.models import Membership

    if not Membership.objects.filter(org=org, user=host, status="active").exists():
        raise ApiError(404, "not_found", "Booking page not found.")
    event_types = EventType.objects.filter(
        org=org, owner_user=host, visibility="public", status="active", deleted_at__isnull=True
    ).order_by("name")
    return _booking_page_payload(org, host, event_types)


@api_route(methods=("GET",), auth="public")
def public_booking_page_team(request, org_slug, team_slug):
    from apps.orgs.models import Organization, Team, TeamMembership
    from apps.scheduling.models import EventType

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Booking page not found.")
    team = Team.objects.filter(org=org, slug=team_slug, status="active", deleted_at__isnull=True).first()
    if not team:
        raise ApiError(404, "not_found", "Booking page not found.")
    tm_rows = list(TeamMembership.objects.filter(team=team).select_related("user").order_by("created_at"))
    members = [tm.user.name_for_display for tm in tm_rows]
    host = team.manager or (tm_rows[0].user if tm_rows else org.owner)
    event_types = EventType.objects.filter(
        org=org, team=team, visibility="public", status="active", deleted_at__isnull=True
    ).order_by("name")
    return _booking_page_payload(org, host, event_types, members=members)


# --------------------------------------------------------------------------------------
# routing forms (public evaluate)
# --------------------------------------------------------------------------------------


def _rule_matches(when: dict, answers: dict) -> bool:
    qid = when.get("qid")
    op = when.get("op")
    expected = when.get("value")
    actual = answers.get(qid)
    try:
        if op == "eq":
            return str(actual) == str(expected)
        if op == "neq":
            return str(actual) != str(expected)
        if op == "in":
            options = expected if isinstance(expected, list) else [expected]
            return str(actual) in [str(o) for o in options]
        if op == "contains":
            if isinstance(actual, (list, tuple)):
                return str(expected) in [str(a) for a in actual]
            return str(expected).lower() in str(actual or "").lower()
        if op == "gt":
            return float(actual) > float(expected)
        if op == "lt":
            return float(actual) < float(expected)
    except (TypeError, ValueError):
        return False
    return False


@api_route(methods=("POST",), auth="public")
def public_routing_evaluate(request, org_slug, slug):
    from apps.orgs.models import Organization
    from apps.scheduling.models import EventType, RoutingForm

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Routing form not found.")
    form = RoutingForm.objects.filter(org=org, slug=slug, is_active=True, deleted_at__isnull=True).first()
    if not form:
        raise ApiError(404, "not_found", "Routing form not found.")

    answers = request.json.get("answers")
    if not isinstance(answers, dict):
        raise ApiError(400, "invalid_answers", "Field 'answers' must be an object.")

    matched_event_type = None
    for rule in form.rules or []:
        when = rule.get("when") or {}
        then = rule.get("then")
        if not then:
            continue
        if _rule_matches(when, answers):
            matched_event_type = EventType.objects.filter(id=then, org=org, status="active").first()
            if matched_event_type:
                break

    if matched_event_type is None and form.default_event_type_id:
        matched_event_type = EventType.objects.filter(
            id=form.default_event_type_id, org=org, status="active"
        ).first()

    if matched_event_type is None:
        return {"matched": False}
    return {
        "matched": True,
        "event_type_id": str(matched_event_type.id),
        "event_type": {
            "slug": matched_event_type.slug,
            "name": matched_event_type.name,
            "duration_options": matched_event_type.effective_durations,
        },
    }


# --------------------------------------------------------------------------------------
# booking ICS via management token
# --------------------------------------------------------------------------------------


@api_route(methods=("GET",), auth="public")
def public_booking_ics(request, booking_id):
    token = request.GET.get("t") or ""
    if not token or verify_management_token(token) != str(booking_id):
        raise ApiError(403, "invalid_token", "Invalid or expired booking management token.")

    from apps.scheduling.models import Booking

    booking = (
        Booking.objects.select_related("event_type", "host_user", "org")
        .filter(id=booking_id)
        .first()
    )
    if not booking:
        raise ApiError(404, "not_found", "Booking not found.")

    host = booking.host_user
    status_map = {"cancelled": "CANCELLED"}
    content = booking_ics(
        uid=str(booking.id),
        title=f"{booking.event_type.name} — {host.name_for_display}",
        starts_at=booking.starts_at,
        ends_at=booking.ends_at,
        organizer_name=host.name_for_display,
        organizer_email=host.email,
        attendee_name=booking.attendee_name,
        attendee_email=booking.attendee_email,
        location=booking.location_value or booking.event_type.location_value or "",
        description=booking.event_type.description or "",
        status=status_map.get(booking.status, "CONFIRMED"),
        manage_url=f"{settings.MANAGEMENT_LINK_BASE}/{booking.id}",
    )
    resp = HttpResponse(content, content_type="text/calendar; charset=utf-8")
    resp["Content-Disposition"] = f'attachment; filename="booking-{booking.id}.ics"'
    return resp


# --------------------------------------------------------------------------------------
# avatar serving (safe static route)
# --------------------------------------------------------------------------------------


_AVATAR_CONTENT_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}


@api_route(methods=("GET",), auth="public")
def avatar_response(request, filename: str) -> FileResponse:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise ApiError(404, "not_found", "File not found.")
    avatars_dir = (settings.UPLOADS_DIR / "avatars").resolve()
    target = (avatars_dir / filename).resolve()
    # resolved file must live directly inside the avatars dir — no traversal,
    # no symlink escape
    if target.parent != avatars_dir or not target.is_file():
        raise ApiError(404, "not_found", "File not found.")
    content_type = _AVATAR_CONTENT_TYPES.get(target.suffix.lower())
    if not content_type:
        raise ApiError(404, "not_found", "File not found.")
    resp = FileResponse(open(target, "rb"), content_type=content_type)
    resp["Cache-Control"] = "public, max-age=86400"
    resp["Content-Disposition"] = f'inline; filename="{target.name}"'
    return resp


# --------------------------------------------------------------------------------------
# public booking creation (embeddable widget + third-party pages)
# --------------------------------------------------------------------------------------


@api_route(methods=("POST",), auth="public", rate="10/60")
def public_bookings_create(request):
    """Create a booking from the embeddable widget / any public page.

    The widget cannot talk to the engine directly on arbitrary origins, so it
    posts here. The ALTCHA human check is enforced, then the payload is
    forwarded to the scheduling engine, which owns booking concurrency."""
    from aether_shared import altcha as altcha_lib

    body = request.json or {}
    try:
        altcha_lib.require_solved(body.get("altcha"))
    except altcha_lib.AltchaError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None

    org_slug = str(body.get("org_slug") or "")
    event_type_id = str(body.get("event_type_id") or "")
    start = body.get("start") or ""
    attendee = body.get("attendee") or {}
    if not org_slug or not event_type_id or not start:
        raise ApiError(400, "invalid_body", "org_slug, event_type_id and start are required.")
    if not isinstance(attendee, dict) or not attendee.get("email") or not attendee.get("name"):
        raise ApiError(400, "invalid_body", "attendee.name and attendee.email are required.")

    # the event type must belong to the advertised org (prevents cross-org abuse)
    from apps.orgs.models import Organization
    from apps.scheduling.models import EventType

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Booking page not found.")
    et = EventType.objects.filter(
        id=event_type_id, org=org, visibility="public", status="active", deleted_at__isnull=True
    ).first()
    if not et:
        raise ApiError(404, "not_found", "Event type not found.")

    forward = {
        "event_type_id": str(et.id),
        "start": start,
        "duration_minutes": body.get("duration_minutes"),
        "attendee": {
            "name": str(attendee.get("name"))[:120],
            "email": str(attendee.get("email"))[:254],
            "timezone": str(attendee.get("timezone") or "UTC")[:64],
            "phone": str(attendee.get("phone") or "")[:32],
        },
        "answers": body.get("answers") or {},
        "idempotency_key": body.get("idempotency_key"),
        "altcha": body.get("altcha"),
    }
    from core.engine_client import engine_request

    return engine_request("POST", "/bookings", json_body=forward, request=None)


# --------------------------------------------------------------------------------------
# calendar feed
# --------------------------------------------------------------------------------------


@api_route(methods=("GET",), auth="public")
def calendar_feed(request, token):
    from apps.accounts.models import User
    from apps.scheduling.models import Booking

    user = User.objects.filter(calendar_feed_token=token).first()
    if not user:
        raise ApiError(404, "not_found", "Feed not found.")

    now = utcnow()
    events = []
    for b in (
        Booking.objects.filter(host_user=user, status__in=("confirmed", "completed"), starts_at__gte=now)
        .select_related("event_type")
        .order_by("starts_at")[:500]
    ):
        if b.starts_at > now + timedelta(days=90):
            break
        events.append({
            "uid": str(b.id),
            "starts_at": b.starts_at,
            "ends_at": b.ends_at,
            "title": f"{b.event_type.name} — {b.attendee_name}",
            "description": b.event_type.name,
            "status": b.status,
        })
    content = feed_ics(events)
    resp = HttpResponse(content, content_type="text/calendar; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="aether-feed.ics"'
    return resp


# --------------------------------------------------------------------------------------
# URL wiring — the public API surface (mounted under /api/v1/ by apps.platform.urls).
# Avatar serving and the calendar feed are wired at the SITE ROOT by
# core/public_urls.py (they are NOT part of the versioned API namespace).
# --------------------------------------------------------------------------------------


public_urlpatterns = [
    # --- site content ---
    path("public/site", public_site),
    path("public/legal/<slug:slug>", public_legal),
    # --- analytics event capture (rate-limited) ---
    path("public/analytics/events", public_analytics_event),
    # --- public booking pages (team variant first: literal "team" segment) ---
    path("public/booking-page/<slug:org_slug>", public_booking_page_org),
    path("public/booking-page/<slug:org_slug>/team/<slug:team_slug>", public_booking_page_team),
    path("public/booking-page/<slug:org_slug>/<slug:user_slug>", public_booking_page_user),
    # --- public booking creation (embeddable widget; ALTCHA-protected) ---
    path("public/bookings", public_bookings_create),
    # --- routing forms (public evaluate) ---
    path("public/routing/<slug:org_slug>/<slug:slug>/evaluate", public_routing_evaluate),
    # --- booking ICS via signed management token (?t=) ---
    path("public/bookings/<uuid:booking_id>/ics", public_booking_ics),
]
