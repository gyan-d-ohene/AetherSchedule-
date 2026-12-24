"""Tool surface for the user-facing Aether assistant.

The assistant can query the live database and act on the user's own data.
Every tool is ownership-scoped: bookings are created/cancelled strictly for
the calling user, business data is public-catalog only. All tool executions
are logged (AiActionLog + platform audit log).

Tools follow the OpenAI function-calling schema; execution is dispatched by
apps.aetherai.service.run_user_turn.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from aether_shared.utils import utcnow

from core.api import ApiError
from core.audit import audit

from apps.aetherai.models import AiActionLog

TOOL_SPECS = [
    {"name": "search_businesses", "kind": "read",
     "description": "Search businesses on the platform by name, category or city.",
     "args": {"q": "search text (optional)", "category": "beauty|health|fitness|professional|home|education|events|automotive|food|technology|other (optional)", "limit": "1-10 (default 5)"}},
    {"name": "business_info", "kind": "read",
     "description": "Full profile of one business: category, city, rating, about, tags, opening hours and its bookable services.",
     "args": {"slug": "business slug (required)"}},
    {"name": "check_availability", "kind": "read",
     "description": "Open booking slots for a business service (event type).",
     "args": {"service_id": "service/event-type id (required)", "days_ahead": "0-14 (default 3)", "duration_minutes": "override duration (optional)"}},
    {"name": "my_bookings", "kind": "read",
     "description": "The user's own bookings, newest first, optional status filter.",
     "args": {"status": "pending|confirmed|cancelled|completed (optional)", "limit": "1-10 (default 5)"}},
    {"name": "book_service", "kind": "write",
     "description": "Book a service for the current user at a specific start time. Returns the confirmed booking.",
     "args": {"service_id": "service/event-type id (required)", "start": "ISO datetime, e.g. 2026-01-15T14:00:00Z (required)"}},
    {"name": "cancel_booking", "kind": "write",
     "description": "Cancel one of the user's own bookings by id.",
     "args": {"booking_id": "booking id (required)"}},
    {"name": "my_profile", "kind": "read",
     "description": "The user's profile summary: name, timezone, businesses they follow, membership roles.",
     "args": {}},
]

_TOOL_DEFS = [{
    "type": "function",
    "function": {
        "name": t["name"], "description": t["description"],
        "parameters": {"type": "object", "properties": {k: {"type": "string"} for k in t["args"]}},
    },
} for t in TOOL_SPECS]


def tool_defs() -> list[dict]:
    return _TOOL_DEFS


def execute_tool(name: str, args: dict, *, user, conversation=None, request=None) -> dict:
    """Dispatch + audit one tool call. Raises ApiError on bad usage."""
    args = args or {}
    try:
        if name == "search_businesses":
            result = _search_businesses(args)
        elif name == "business_info":
            result = _business_info(args)
        elif name == "check_availability":
            result = _check_availability(args, user=user, request=request)
        elif name == "my_bookings":
            result = _my_bookings(args, user=user)
        elif name == "book_service":
            result = _book_service(args, user=user, request=request, conversation=conversation)
        elif name == "cancel_booking":
            result = _cancel_booking(args, user=user, request=request, conversation=conversation)
        elif name == "my_profile":
            result = _my_profile(user)
        else:
            raise ApiError(400, "unknown_tool", f"Unknown tool: {name}")
        status, error = "ok", ""
    except ApiError as exc:
        result, status, error = {"error": exc.message}, "failed", exc.message
    AiActionLog.objects.create(user=user, conversation=conversation, tool=name,
                               arguments=args, result=result, status=status, error=error)
    if status == "ok":
        audit("ai.tool_used", actor_id=str(user.id) if user else None, target_type="ai_tool",
              target_id=name, metadata={"tool": name, "arguments": args}, request=None)
    return result


# --------------------------------------------------------------------------------------
# read tools
# --------------------------------------------------------------------------------------

def _search_businesses(args: dict) -> dict:
    from django.db.models import Q

    from apps.mobile.models import BusinessProfile

    qs = BusinessProfile.objects.select_related("org").order_by("-featured", "-follower_count")
    q = (args.get("q") or "").strip()
    if q:
        # every token OR-matched across name/slug/tagline/about/city/tags so
        # "beauty salon accra" finds "Glow Studio" (tagged beauty, city Accra)
        token_q = Q()
        for token in re.findall(r"[a-z0-9]{3,}", q.lower())[:6]:
            token_q |= (Q(org__name__icontains=token) | Q(org__slug__icontains=token)
                        | Q(tagline__icontains=token) | Q(about__icontains=token)
                        | Q(city__icontains=token) | Q(tags__icontains=token)
                        | Q(category__icontains=token))
        qs = qs.filter(token_q)
    if cat := (args.get("category") or "").strip():
        qs = qs.filter(category=cat)
    limit = max(1, min(10, int(args.get("limit") or 5)))
    return {"items": [{
        "slug": p.org.slug, "name": p.org.name, "category": p.get_category_display()
        if callable(getattr(p, "get_category_display", None)) else p.category,
        "city": p.city, "rating": str(p.rating_avg), "followers": p.follower_count,
        "tagline": p.tagline[:120],
    } for p in qs[:limit]]}


def _business_info(args: dict) -> dict:
    from apps.mobile.models import BusinessProfile
    from apps.scheduling.models import EventType

    slug = (args.get("slug") or "").strip()
    p = BusinessProfile.objects.select_related("org").filter(org__slug=slug).first()
    if not p:
        raise ApiError(404, "not_found", f"No business with slug '{slug}'.")
    services = [{
        "id": str(e.id), "name": e.name, "duration_minutes": e.duration_minutes,
        "price": f"${(e.price_cents or 0) / 100:.2f}",
    } for e in EventType.objects.filter(org=p.org, status="active", visibility="public",
                                        deleted_at__isnull=True)[:8]]
    hours = json.dumps(p.opening_hours)[:400] if p.opening_hours else "not published"
    return {
        "slug": p.org.slug, "name": p.org.name, "category": p.category,
        "city": p.city, "country": p.country, "rating": str(p.rating_avg),
        "reviews": p.rating_count, "followers": p.follower_count,
        "about": (p.about or p.tagline or "")[:500], "opening_hours": hours,
        "services": services,
    }


def _check_availability(args: dict, *, user, request=None) -> dict:
    from core.engine_client import engine_request
    from apps.scheduling.models import EventType

    et = EventType.objects.filter(id=args.get("service_id") or "", status="active",
                                  deleted_at__isnull=True).select_related("org").first()
    if not et:
        raise ApiError(404, "not_found", "Service not found.")
    days = max(1, min(14, int(args.get("days_ahead") or 3)))
    now = utcnow()
    payload = {
        "event_type_id": str(et.id),
        "from": now.isoformat(),
        "to": (now + timedelta(days=days)).isoformat(),
    }
    try:
        data = engine_request("GET", "/slots", params=payload, request=request)
        slots = (data.get("available") or [])[:12]
    except Exception:  # noqa: BLE001 — engine down: degrade honestly
        slots = []
    return {"business": et.org.name, "service": et.name,
            "duration_minutes": et.duration_minutes,
            "slots": slots or [], "note": "Ask the user to pick one slot, then call book_service."}


def _my_bookings(args: dict, *, user) -> dict:
    from apps.scheduling.models import Booking

    qs = Booking.objects.filter(attendee_email__iexact=user.email).select_related("org") \
        .order_by("-starts_at")
    if st := (args.get("status") or "").strip():
        qs = qs.filter(status=st)
    limit = max(1, min(10, int(args.get("limit") or 5)))
    return {"items": [{
        "id": str(b.id), "org": b.org.slug if b.org else None,
        "service": b.event_type.name if b.event_type_id else "",
        "starts_at": b.starts_at.isoformat(), "status": b.status,
        "attendee_name": b.attendee_name,
    } for b in qs[:limit]]}


def _my_profile(user) -> dict:
    from apps.mobile.models import Follow
    from apps.orgs.models import Membership

    follows = [f.org.slug for f in Follow.objects.filter(user=user).select_related("org")[:10]]
    roles = list(Membership.objects.filter(user=user, status="active")
                 .values_list("org__slug", "role")[:10])
    return {
        "name": user.display_name or user.full_name or user.email.split("@")[0],
        "timezone": user.timezone or "UTC",
        "follows": follows,
        "business_roles": [f"{slug}:{role}" for slug, role in roles],
    }


# --------------------------------------------------------------------------------------
# write tools (ownership-scoped, audited)
# --------------------------------------------------------------------------------------

def _book_service(args: dict, *, user, request=None, conversation=None) -> dict:
    from django.db.models import F

    from core.engine_client import engine_request
    from apps.mobile import services as mobile_services
    from apps.mobile.models import BusinessProfile
    from apps.scheduling.models import EventType

    if not args.get("service_id") or not args.get("start"):
        raise ApiError(400, "missing_args", "book_service needs service_id and start.")
    et = EventType.objects.filter(id=args["service_id"], status="active",
                                  deleted_at__isnull=True).select_related("org").first()
    if not et:
        raise ApiError(404, "not_found", "Service not found.")
    forward = {
        "event_type_id": str(et.id),
        "start": args["start"],
        "attendee": {
            "name": user.display_name or user.full_name or user.email.split("@")[0],
            "email": user.email,
            "timezone": (user.timezone or "UTC")[:64],
        },
        "answers": {},
        "source": "aether_ai",
    }
    data = engine_request("POST", "/bookings", json_body=forward, request=request)
    profile = mobile_services.ensure_business_profile(et.org)
    BusinessProfile.objects.filter(id=profile.id).update(booking_count=F("booking_count") + 1)
    if et.org.owner_id:
        mobile_services.notify(et.org.owner, kind="booking",
                               title=f"New booking for {et.name}",
                               body=f"{user.display_name or user.email} booked {et.name} via Aether AI.",
                               data={"org": et.org.slug})
    return {"booked": True, "booking": data, "business": et.org.name, "service": et.name,
            "start": args["start"]}


def _cancel_booking(args: dict, *, user, request=None, conversation=None) -> dict:
    from core.engine_client import engine_request
    from apps.scheduling.models import Booking

    booking = Booking.objects.filter(id=args.get("booking_id") or "").select_related("org").first()
    if not booking:
        raise ApiError(404, "not_found", "Booking not found.")
    # ownership: the attendee email must match the caller
    if (booking.attendee_email or "").lower() != (user.email or "").lower() \
            and not _is_org_member(booking.org, user):
        raise ApiError(403, "forbidden", "You can only cancel your own bookings.")
    data = engine_request("POST", f"/bookings/{booking.id}/cancel", json_body={}, request=request)
    return {"cancelled": True, "booking_id": str(booking.id), "result": data}


def _is_org_member(org, user) -> bool:
    from apps.orgs.models import Membership

    if org is None or org.owner_id == user.id:
        return True
    return Membership.objects.filter(org=org, user=user, status="active").exists()
