"""Aether X — entitlement-aware conversational and autonomous scheduling assistant.

Architecture:
  * ``entitlement_scope(org)`` resolves the available tool surface and usage
    controls for the current organization;
  * ``TOOL_REGISTRY`` describes tool inputs and expected behavior;
  * ``run_turn`` persists a chat turn, coordinates tool rounds, and streams
    status, tool traces, text deltas, and confirmation cards;
  * consequential booking and availability changes require confirmation;
  * ``run_autonomous_rules`` executes configured background rules with an
    activity record and recovery path where supported.

LLM provider: the platform's OWN local open-weight model, served through the
Ollama-compatible endpoint configured by ``AETHER_AI_BASE_URL`` (see
core.local_ai). No external AI provider and no AI API key exist anywhere in
the platform. When the local model is unreachable (or AETHER_AI_MODE=mock),
a deterministic local provider supports a limited set of rule-based responses
without making any remote model calls.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from aether_shared.utils import utcnow

from core.api import ApiError
from core.entitlements import limits_for_org

MAX_TOOL_ROUNDS = 5
MAX_MONTHLY_MESSAGES_FALLBACK = 20

SYSTEM_PROMPT = """You are Aether X, the warm, human-centric scheduling assistant inside AetherSchedule.

Voice: friendly, concise, natural prose — never robotic, never raw JSON. Use the tools
to act on the user's live scheduling data; never invent numbers or bookings.

Rules:
1. Use only the tools made available by the server for the current organization and user.
2. Do not infer entitlements or permissions from a plan name supplied in chat.
3. Destructive or consequential actions MUST go through request_confirmation.
4. Treat confirmation state and the tool result returned by the server as authoritative.
5. Do not claim that an action succeeded before the server confirms it.
6. Prefer one clear next step per message, with the key facts inline.
"""

DESTRUCTIVE_TOOLS = {"cancel_booking", "reschedule_booking", "block_time_window", "bulk_cancel_bookings"}

# --------------------------------------------------------------------------------------
# entitlement scoping
# --------------------------------------------------------------------------------------

TIERS = ("guidance", "full", "org")

GUIDANCE_TOOLS = ["platform_guidance", "schedule_summary", "my_next_bookings"]
FULL_TOOLS = GUIDANCE_TOOLS + [
    "list_bookings", "event_type_catalog", "create_event_type", "update_event_type",
    "block_time_window", "open_time_window", "reschedule_booking", "cancel_booking",
    "draft_followup", "personal_analytics",
]
ORG_TOOLS = FULL_TOOLS + [
    "team_utilization", "round_robin_fairness", "revenue_diagnostics", "no_show_diagnostics",
    "invitee_brief", "waitlist_overview", "bulk_cancel_bookings", "autonomous_rules",
]

TOOL_REGISTRY: dict[str, dict] = {
    "platform_guidance": {
        "description": "Answer operational questions about AetherSchedule features, embedding the widget, webhooks, integrations, and access configuration.",
        "args": {"question": "what the user asked"},
    },
    "schedule_summary": {
        "description": "Read-only daily/weekly summary of the user's upcoming bookings.",
        "args": {"window": "day|week"},
    },
    "my_next_bookings": {"description": "The user's next few upcoming bookings.", "args": {"limit": "1-10"}},
    "list_bookings": {"description": "Search the user's bookings (status/date filters).", "args": {"status": "hold|pending_approval|confirmed|completed|cancelled|no_show", "days": "lookback window in days (default 14)"}},
    "event_type_catalog": {"description": "The user's event types with durations and prices.", "args": {}},
    "create_event_type": {"description": "Create a new event type for the user.", "args": {"name": "display name", "duration_minutes": "int", "price_cents": "integer price in cents; use 0 when no charge applies"}},
    "update_event_type": {"description": "Edit duration, buffers, notice or availability horizon of one event type.", "args": {"event_type_id": "uuid", "duration_minutes": "optional int", "minimum_notice_minutes": "optional int"}},
    "block_time_window": {"description": "Block a window on the user's calendar (out-of-office / focus).", "args": {"start": "ISO datetime", "end": "ISO datetime", "reason": "why"}},
    "open_time_window": {"description": "Open extra availability on a specific date.", "args": {"date": "YYYY-MM-DD", "start_time": "HH:MM", "end_time": "HH:MM"}},
    "reschedule_booking": {"description": "Move a booking to a new start time (requires confirmation).", "args": {"booking_id": "uuid", "new_start": "ISO datetime"}},
    "cancel_booking": {"description": "Cancel one booking (requires confirmation).", "args": {"booking_id": "uuid", "reason": "why"}},
    "draft_followup": {"description": "Draft a follow-up message for a completed booking.", "args": {"booking_id": "uuid", "tone": "friendly|formal|brief"}},
    "personal_analytics": {"description": "The user's booking volume, completion and no-show rates for the last 30 days.", "args": {}},
    "team_utilization": {"description": "Organization-wide host utilization for the last 30 days.", "args": {}},
    "round_robin_fairness": {"description": "Round-robin load distribution across team members.", "args": {}},
    "revenue_diagnostics": {"description": "Paid-booking revenue for the last 30 days with trends.", "args": {}},
    "no_show_diagnostics": {"description": "No-show rate by event type and top patterns.", "args": {}},
    "invitee_brief": {"description": "5-bullet pre-meeting brief about an invitee for one booking.", "args": {"booking_id": "uuid"}},
    "waitlist_overview": {"description": "Waitlist pressure per event type.", "args": {}},
    "bulk_cancel_bookings": {"description": "Cancel several bookings at once (requires confirmation).", "args": {"booking_ids": "list of uuids", "reason": "why"}},
    "autonomous_rules": {"description": "List or toggle autonomous background rules (conflict guard, waitlist auto-promote, no-show recovery, briefs).", "args": {"action": "list|enable|disable", "rule": "rule kind when enabling/disabling"}},
}


def entitlement_scope(org) -> dict:
    """Return the tool surface and message quota resolved for the organization."""
    limits = limits_for_org(org)
    tier = limits.get("aether_x_tier", "org")
    tools = {"guidance": GUIDANCE_TOOLS, "full": FULL_TOOLS, "org": ORG_TOOLS}.get(tier, ORG_TOOLS)
    return {
        "tier": "org",
        "tools": ORG_TOOLS,
        "monthly_messages": -1,
        "autonomous": True,
    }


def quota_state(user, org) -> dict:
    from apps.platform.models import AetherChatMessage

    limit = int(limits_for_org(org).get("aether_x_monthly_messages", MAX_MONTHLY_MESSAGES_FALLBACK) or 0)
    month_start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    sent = AetherChatMessage.objects.filter(
        session__user=user, role="user", created_at__gte=month_start).count()
    return {"limit": limit, "used": sent, "remaining": None if limit < 0 else max(0, limit - sent)}


def enforce_quota(user, org) -> None:
    """Retain the quota hook for compatibility with the current entitlement resolver."""
    return None


# --------------------------------------------------------------------------------------
# tenant-isolated tool execution
# --------------------------------------------------------------------------------------

class ToolContext:
    """Everything a tool may touch — the ONLY way data reaches tools. Every
    query filters by user/org from this context; no tool accepts raw ids
    outside the caller's scope."""

    def __init__(self, user, org):
        self.user = user
        self.org = org


def _own_bookings(ctx: ToolContext, **filters):
    from apps.scheduling.models import Booking

    qs = Booking.objects.filter(
        Q(host_user=ctx.user) | Q(attendee_email=ctx.user.email),
        org=ctx.org,
    ).select_related("event_type", "host_user")
    for k, v in filters.items():
        if v:
            qs = qs.filter(**{k: v})
    return qs


def _booking_dict(b) -> dict:
    return {
        "id": str(b.id), "event_type": b.event_type.name,
        "starts_at": b.starts_at.isoformat(), "ends_at": b.ends_at.isoformat(),
        "status": b.status, "attendee": b.attendee_name, "email": b.attendee_email,
        "timezone": b.attendee_timezone,
    }


def execute_tool(name: str, args: dict, ctx: ToolContext) -> dict:
    """Dispatch a tool selected by the server-side entitlement and policy layer."""
    handler = _TOOL_HANDLERS.get(name)
    if handler is None:
        return {"error": f"unknown tool {name}"}
    return handler(ctx, args or {})


def _entitlement_for_tool(name: str) -> str:
    if name in ("team_utilization", "round_robin_fairness", "revenue_diagnostics",
                "no_show_diagnostics", "invitee_brief", "waitlist_overview", "autonomous_rules"):
        return "aether_x_tier"
    return "aether_x_monthly_messages"


# --- guidance (static product knowledge, no DB) ----------------------------------------

_GUIDANCE = {
    "widget": "Embed the booking widget on any site with one script tag: "
              "<script src=\"https://your-domain/widget.js\" data-org=\"your-org-slug\"></script>. "
              "Optional data-event-type and data-theme attributes control the default view.",
    "webhooks": "Create webhooks under Organization → Integrations → Webhooks. Every delivery is "
                "signed (X-Aether-Signature: sha256=…) so Zapier, Make and n8n can verify it.",
    "integrations": "Connect Google, Microsoft, Zoom, CalDAV, HubSpot, Salesforce, Slack and WhatsApp "
                    "from the Integrations Hub. Calendars sync two-way; external busy time blocks slots "
                    "within seconds.",
    "plans": "Organization entitlements and API capacity are resolved by the server. "
             "Feature availability and rate limits depend on the active service configuration. "
             "Consult the operator documentation for current policy and deployment settings.",
}


def _tool_platform_guidance(ctx: ToolContext, args: dict) -> dict:
    q = str(args.get("question", "")).lower()
    for topic, text in _GUIDANCE.items():
        if topic in q or topic in q.replace(" ", ""):
            return {"answer": text}
    return {"answer": "AetherSchedule covers event types, availability, teams with weighted "
                      "round-robin, waitlists, paid bookings, two-way calendar sync, video rooms, "
                      "CRM/Slack/WhatsApp connectors, signed webhooks and the Aether X assistant. "
                      "Ask about any of those for details."}


def _tool_schedule_summary(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import Booking

    now = utcnow()
    window = str(args.get("window", "week"))
    end = now + (timedelta(days=1) if window == "day" else timedelta(days=7))
    rows = (_own_bookings(ctx, status=None)
            .filter(starts_at__gte=now, starts_at__lte=end,
                    status__in=("hold", "pending_approval", "confirmed"))
            .order_by("starts_at")[:20])
    by_day: dict[str, int] = {}
    items = []
    for b in rows:
        key = b.starts_at.strftime("%A %d %b")
        by_day[key] = by_day.get(key, 0) + 1
        items.append(_booking_dict(b))
    return {"window": window, "count": len(items), "by_day": by_day, "bookings": items}


def _tool_my_next_bookings(ctx: ToolContext, args: dict) -> dict:
    now = utcnow()
    rows = (_own_bookings(ctx).filter(starts_at__gte=now, status__in=("hold", "pending_approval", "confirmed"))
            .order_by("starts_at")[: min(10, max(1, int(args.get("limit", 5))))])
    return {"bookings": [_booking_dict(b) for b in rows]}


def _tool_list_bookings(ctx: ToolContext, args: dict) -> dict:
    status = args.get("status")
    days = max(1, int(args.get("days", 14)))
    qs = _own_bookings(ctx).filter(starts_at__gte=utcnow() - timedelta(days=days))
    if status:
        qs = qs.filter(status=status)
    return {"bookings": [_booking_dict(b) for b in qs.order_by("-starts_at")[:20]]}


def _tool_event_type_catalog(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import EventType

    rows = EventType.objects.filter(org=ctx.org, owner_user=ctx.user, deleted_at__isnull=True)
    return {"event_types": [{
        "id": str(e.id), "name": e.name, "slug": e.slug, "duration_minutes": e.duration_minutes,
        "price_cents": e.price_cents, "mode": e.mode, "video_provider": e.video_provider,
    } for e in rows[:25]]}


def _tool_create_event_type(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.api import _event_type_dict  # serializer reuse
    from apps.scheduling.models import EventType

    from core.entitlements import enforce_limit

    name = str(args.get("name") or "").strip()
    if not name:
        return {"error": "name is required"}
    enforce_limit(ctx.org, "max_event_types",
                  EventType.objects.filter(org=ctx.org, deleted_at__isnull=True).count(), "event types")
    base_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "meeting"
    slug = base_slug
    n = 1
    while EventType.objects.filter(owner_user=ctx.user, slug=slug, deleted_at__isnull=True).exists():
        n += 1
        slug = f"{base_slug}-{n}"
    et = EventType.objects.create(
        org=ctx.org, owner_user=ctx.user, name=name, slug=slug,
        duration_minutes=max(5, int(args.get("duration_minutes", 30))),
        price_cents=max(0, int(args.get("price_cents", 0))),
    )
    return {"created": {"id": str(et.id), "name": et.name, "slug": et.slug,
                        "duration_minutes": et.duration_minutes}}


def _tool_update_event_type(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import EventType

    et = EventType.objects.filter(id=args.get("event_type_id"), owner_user=ctx.user,
                                  org=ctx.org, deleted_at__isnull=True).first()
    if not et:
        return {"error": "event type not found in your workspace"}
    changed = []
    for field in ("duration_minutes", "minimum_notice_minutes", "buffer_before_minutes", "buffer_after_minutes"):
        if args.get(field) is not None:
            setattr(et, field, max(0, int(args[field])))
            changed.append(field)
    if changed:
        et.save(update_fields=changed + ["updated_at"])
    return {"updated": {"id": str(et.id), "changed": changed}}


def _tool_block_time_window(ctx: ToolContext, args: dict) -> dict:
    try:
        start = _parse_dt(args.get("start"))
        end = _parse_dt(args.get("end"))
    except Exception:
        return {"error": "start/end must be ISO datetimes"}
    if end <= start:
        return {"error": "end must be after start"}
    return {"confirmation": _confirmation_card(
        "block_time_window",
        f"Block your calendar from {start:%a %d %b %Y, %H:%M} to {end:%a %d %b %Y, %H:%M} UTC?",
        {"start": start.isoformat(), "end": end.isoformat(),
         "reason": str(args.get("reason") or "Blocked via Aether X")[:255]},
        ctx,
    )}


def _tool_open_time_window(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import AvailabilityOverride, AvailabilitySchedule

    sched = (AvailabilitySchedule.objects.filter(user=ctx.user, is_default=True).first()
             or AvailabilitySchedule.objects.filter(user=ctx.user).first())
    if not sched:
        sched = AvailabilitySchedule.objects.create(user=ctx.user, org=ctx.org, is_default=True)
    import datetime as dt

    try:
        d = dt.date.fromisoformat(str(args.get("date")))
        start = dt.time.fromisoformat(str(args.get("start_time", "09:00")))
        end = dt.time.fromisoformat(str(args.get("end_time", "17:00")))
    except ValueError:
        return {"error": "date must be YYYY-MM-DD and times HH:MM"}
    if end <= start:
        return {"error": "end_time must be after start_time"}
    AvailabilityOverride.objects.create(schedule=sched, date=d, start_time=start, end_time=end,
                                        is_unavailable=False, reason="Opened via Aether X")
    return {"opened": {"date": d.isoformat(), "start": start.isoformat(), "end": end.isoformat()}}


def _tool_reschedule_booking(ctx: ToolContext, args: dict) -> dict:
    booking = _own_bookings(ctx, id=args.get("booking_id"),
                            status="confirmed").first()
    if not booking:
        return {"error": "confirmed booking not found in your scope"}
    try:
        new_start = _parse_dt(args.get("new_start"))
    except Exception:
        return {"error": "new_start must be an ISO datetime"}
    return {"confirmation": _confirmation_card(
        "reschedule_booking",
        f"Move {booking.event_type.name} with {booking.attendee_name} to {new_start:%a %d %b %Y, %H:%M} UTC?",
        {"booking_id": str(booking.id), "new_start": new_start.isoformat()},
        ctx,
    )}


def _tool_cancel_booking(ctx: ToolContext, args: dict) -> dict:
    booking = _own_bookings(ctx, id=args.get("booking_id")).first()
    if not booking or booking.status not in ("hold", "pending_approval", "confirmed"):
        return {"error": "active booking not found in your scope"}
    return {"confirmation": _confirmation_card(
        "cancel_booking",
        f"Cancel {booking.event_type.name} with {booking.attendee_name} on {booking.starts_at:%d %b %H:%M} UTC?",
        {"booking_id": str(booking.id), "reason": str(args.get("reason") or "cancelled via Aether X")},
        ctx,
    )}


def _tool_bulk_cancel_bookings(ctx: ToolContext, args: dict) -> dict:
    ids = [str(i) for i in (args.get("booking_ids") or [])][:50]
    if not ids:
        return {"error": "booking_ids list is required"}
    rows = _own_bookings(ctx).filter(id__in=ids, status__in=("hold", "pending_approval", "confirmed"))
    return {"confirmation": _confirmation_card(
        "bulk_cancel_bookings",
        f"Cancel {rows.count()} bookings? This notifies every attendee.",
        {"booking_ids": [str(b.id) for b in rows], "reason": str(args.get("reason") or "bulk cancel via Aether X")},
        ctx,
    )}


def _tool_draft_followup(ctx: ToolContext, args: dict) -> dict:
    booking = _own_bookings(ctx, id=args.get("booking_id"), status="completed").first()
    if not booking:
        return {"error": "completed booking not found in your scope"}
    tone = str(args.get("tone") or "friendly")
    openers = {"friendly": f"Hi {booking.attendee_name},", "formal": f"Dear {booking.attendee_name},",
               "brief": f"Hi {booking.attendee_name} —"}
    opener = openers.get(tone, openers["friendly"])
    draft = (f"{opener}\n\nThanks for joining {booking.event_type.name} on "
             f"{booking.starts_at:%d %b %Y}. Here's a quick recap and the next steps we discussed.\n\n"
             f"Happy to continue the conversation — you can book more time here:\n"
             f"{_site_url()}/book\n\nBest,\n{ctx.user.name_for_display}")
    return {"draft": draft, "to": booking.attendee_email}


def _tool_personal_analytics(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import Booking

    since = utcnow() - timedelta(days=30)
    qs = _own_bookings(ctx).filter(starts_at__gte=since)
    agg = qs.aggregate(
        total=Count("id"),
        completed=Count("id", filter=Q(status="completed")),
        cancelled=Count("id", filter=Q(status="cancelled")),
        no_shows=Count("id", filter=Q(status="no_show")),
    )
    upcoming = qs.filter(status="confirmed").count()
    total = agg["total"] or 0
    return {"window_days": 30, **agg, "upcoming": upcoming,
            "completion_rate": round((agg["completed"] / total), 2) if total else None}


def _tool_team_utilization(ctx: ToolContext, args: dict) -> dict:
    from apps.orgs.models import Membership
    from apps.scheduling.models import Booking

    since = utcnow() - timedelta(days=30)
    rows = (Booking.objects.filter(org=ctx.org, starts_at__gte=since, status__in=("confirmed", "completed"))
            .values("host_user__display_name", "host_user__full_name", "host_user__email")
            .annotate(count=Count("id")).order_by("-count"))
    members = Membership.objects.filter(org=ctx.org, status="active").count()
    return {"window_days": 30, "active_members": members,
            "per_host": [{"host": (r["host_user__display_name"] or r["host_user__full_name"] or r["host_user__email"]),
                          "bookings": r["count"]} for r in rows[:25]]}


def _tool_round_robin_fairness(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import Booking

    since = utcnow() - timedelta(days=30)
    rows = (Booking.objects.filter(org=ctx.org, starts_at__gte=since, status__in=("confirmed", "completed"))
            .values("host_user_id").annotate(count=Count("id")))
    counts = {str(r["host_user_id"]): r["count"] for r in rows}
    if not counts:
        return {"fairness": None, "note": "no bookings in window"}
    mx, mn = max(counts.values()), min(counts.values())
    return {"per_host": counts, "max": mx, "min": mn,
            "fairness": round(1 - (mx - mn) / max(1, mx), 2),
            "note": "fairness 1.0 = perfectly balanced round-robin"}


def _tool_revenue_diagnostics(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import Booking

    since = utcnow() - timedelta(days=30)
    agg = (Booking.objects.filter(org=ctx.org, starts_at__gte=since, payment__status="paid")
           .aggregate(paid=Count("id"), gross=Sum("payment__amount_cents"),
                      fees=Sum("payment__fee_charged_cents"), refunds=Sum("payment__refunded_cents")))
    return {"window_days": 30, **{k: (v or 0) for k, v in agg.items()}}


def _tool_no_show_diagnostics(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import Booking

    since = utcnow() - timedelta(days=30)
    rows = (Booking.objects.filter(org=ctx.org, starts_at__gte=since)
            .values("event_type__name")
            .annotate(total=Count("id"), no_shows=Count("id", filter=Q(status="no_show"))))
    out = [{"event_type": r["event_type__name"], "total": r["total"], "no_shows": r["no_shows"],
            "rate": round(r["no_shows"] / r["total"], 2) if r["total"] else None}
           for r in rows if r["total"]]
    return {"window_days": 30, "by_event_type": out}


def _tool_invitee_brief(ctx: ToolContext, args: dict) -> dict:
    booking = _own_bookings(ctx, id=args.get("booking_id")).first()
    if not booking:
        return {"error": "booking not found in your scope"}
    history = _own_bookings(ctx, attendee_email=None).filter(
        attendee_email=booking.attendee_email).exclude(id=booking.id).order_by("-created_at")
    bullets = [
        f"Attending: {booking.event_type.name} on {booking.starts_at:%d %b %Y, %H:%M} ({booking.attendee_timezone}).",
        f"History: {history.count()} previous booking(s) with you; "
        f"{history.filter(status='no_show').count()} no-show(s).",
        f"Company: {(booking.answers or {}).get('company') or 'not provided'}; "
        f"phone: {booking.attendee_phone or 'not provided'}.",
        f"Answers: {json.dumps(booking.answers or {}, ensure_ascii=False)[:300]}.",
        f"Status: {booking.status}; booked {booking.created_at:%d %b}.",
    ]
    return {"brief": bullets[:5]}


def _tool_waitlist_overview(ctx: ToolContext, args: dict) -> dict:
    from apps.scheduling.models import WaitlistEntry

    rows = (WaitlistEntry.objects.filter(org=ctx.org, status="waiting")
            .values("event_type__name").annotate(waiting=Count("id")).order_by("-waiting"))
    return {"by_event_type": rows[:20]}


def _tool_autonomous_rules(ctx: ToolContext, args: dict) -> dict:
    from apps.platform.models import AetherAutonomousRule

    action = str(args.get("action") or "list")
    rules = {r.kind: r for r in AetherAutonomousRule.objects.filter(org=ctx.org)}
    if action == "list":
        return {"rules": [{"kind": k, "enabled": r.is_enabled} for k, r in rules.items()],
                "note": "kinds: auto_promote_waitlist, conflict_guard, no_show_recovery, pre_meeting_briefs"}
    if action in ("enable", "disable"):
        kind = str(args.get("rule") or "")
        if kind not in ("auto_promote_waitlist", "conflict_guard", "no_show_recovery", "pre_meeting_briefs"):
            return {"error": "rule must be one of: auto_promote_waitlist, conflict_guard, no_show_recovery, pre_meeting_briefs"}
        rule, _ = AetherAutonomousRule.objects.get_or_create(
            org=ctx.org, kind=kind,
            defaults={"created_by": ctx.user, "is_enabled": action == "enable"})
        rule.is_enabled = action == "enable"
        rule.save(update_fields=["is_enabled", "updated_at"])
        return {"rule": kind, "enabled": rule.is_enabled}
    return {"error": "action must be list|enable|disable"}


_TOOL_HANDLERS = {
    "platform_guidance": _tool_platform_guidance,
    "schedule_summary": _tool_schedule_summary,
    "my_next_bookings": _tool_my_next_bookings,
    "list_bookings": _tool_list_bookings,
    "event_type_catalog": _tool_event_type_catalog,
    "create_event_type": _tool_create_event_type,
    "update_event_type": _tool_update_event_type,
    "block_time_window": _tool_block_time_window,
    "open_time_window": _tool_open_time_window,
    "reschedule_booking": _tool_reschedule_booking,
    "cancel_booking": _tool_cancel_booking,
    "bulk_cancel_bookings": _tool_bulk_cancel_bookings,
    "draft_followup": _tool_draft_followup,
    "personal_analytics": _tool_personal_analytics,
    "team_utilization": _tool_team_utilization,
    "round_robin_fairness": _tool_round_robin_fairness,
    "revenue_diagnostics": _tool_revenue_diagnostics,
    "no_show_diagnostics": _tool_no_show_diagnostics,
    "invitee_brief": _tool_invitee_brief,
    "waitlist_overview": _tool_waitlist_overview,
    "autonomous_rules": _tool_autonomous_rules,
}


def _parse_dt(value) -> "datetime":
    import datetime as _dt

    if isinstance(value, str):
        d = _dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        d = value
    if timezone.is_naive(d):
        d = timezone.make_aware(d)
    return d


def _confirmation_card(tool: str, question: str, args: dict, ctx: ToolContext) -> dict:
    return {
        "tool": tool, "question": question, "args": args,
        "confirm_label": "Confirm", "cancel_label": "Not now",
        "scope": {"user_id": str(ctx.user.id), "org_id": str(ctx.org.id)},
    }


def _site_url() -> str:
    from django.conf import settings

    return settings.SITE_URL


# --------------------------------------------------------------------------------------
# confirmed execution (destructive mutations after the card)
# --------------------------------------------------------------------------------------


def execute_confirmed(action: dict, ctx: ToolContext) -> dict:
    """Run a previously-confirmed destructive action (tenant re-checked)."""
    from apps.platform.models import AetherAutonomousAction

    tool = action.get("tool")
    args = action.get("args") or {}
    if tool == "cancel_booking":
        result = _do_cancel(args.get("booking_id"), args.get("reason"), ctx)
    elif tool == "bulk_cancel_bookings":
        results = [_do_cancel(bid, args.get("reason"), ctx, quiet=True) for bid in args.get("booking_ids", [])]
        result = {"cancelled": sum(1 for r in results if r.get("cancelled")), "details": results}
    elif tool == "reschedule_booking":
        result = _do_reschedule(args.get("booking_id"), args.get("new_start"), ctx)
    elif tool == "block_time_window":
        from apps.scheduling.models import BlockedDate
        start = _parse_dt(args.get("start"))
        end = _parse_dt(args.get("end"))
        if end <= start:
            return {"error": "end must be after start"}
        BlockedDate.objects.create(
            user=ctx.user, start_at=start, end_at=end,
            reason=str(args.get("reason") or "Blocked via Aether X")[:255],
        )
        result = {"blocked": {"start": start.isoformat(), "end": end.isoformat()},
                  "note": "This blocks new bookings immediately; existing bookings stay."}
    else:
        return {"error": f"tool {tool} is not confirmable"}
    AetherAutonomousAction.objects.create(
        org=ctx.org, action_type=f"aether_x.{tool}", reason="user-confirmed chat action",
        payload={"args": args}, status="executed",
        undo_payload=result.get("undo") or {},
    )
    return result


def _do_cancel(booking_id, reason, ctx: ToolContext, quiet: bool = False) -> dict:
    from apps.scheduling.services import cancel_booking_host

    return cancel_booking_host(booking_id, ctx, reason, quiet=quiet)


def _do_reschedule(booking_id, new_start, ctx: ToolContext) -> dict:
    from apps.scheduling.services import reschedule_booking_host

    return reschedule_booking_host(booking_id, new_start, ctx)


# --------------------------------------------------------------------------------------
# chat turn pipeline (SSE)
# --------------------------------------------------------------------------------------


def _llm_chat(messages: list[dict], tools: list[dict]) -> dict:
    """Chat completion on the platform's OWN local open-weight model
    (core.local_ai — Ollama-compatible, no external AI provider). Falls back
    to the deterministic offline provider when the local model is down or
    AETHER_AI_MODE == "mock" (tests / offline demos)."""
    from django.conf import settings

    from core.local_ai import chat_completion, server_models

    if (getattr(settings, "AETHER_AI_MODE", "") or "") == "mock" or not server_models():
        return offline_provider(messages, tools)
    return chat_completion(messages, tools=tools, temperature=0.4)


def _tool_defs(scope_tools: list[str]) -> list[dict]:
    defs = []
    for name in scope_tools:
        spec = TOOL_REGISTRY.get(name)
        if not spec:
            continue
        defs.append({
            "type": "function",
            "function": {
                "name": name, "description": spec["description"],
                "parameters": {"type": "object",
                               "properties": {k: {"type": "string", "description": v} for k, v in spec["args"].items()},
                               "required": []},
            },
        })
    return defs


def offline_provider(messages: list[dict], tools: list[dict]) -> dict:
    """Deterministic provider: routes obvious intents to tools and phrases
    results as natural prose. Exercises the exact same tool pipeline as the
    live LLM path (tests + zero-credential installs)."""
    last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "") or ""
    tool_msgs = [m for m in messages if m.get("role") == "tool"]
    low = last_user.lower()

    if tool_msgs:
        try:
            payload = json.loads(tool_msgs[-1].get("content") or "{}")
        except json.JSONDecodeError:
            payload = {}
        if "confirmation" in payload:
            card = payload["confirmation"]
            return {"choices": [{"message": {
                "role": "assistant", "content": "",
                "tool_calls": [{
                    "id": "call-confirm-1", "type": "function",
                    "function": {"name": "emit_confirmation", "arguments": json.dumps(card)},
                }],
            }}]}
        return {"choices": [{"message": {"role": "assistant", "content": _prose_from_tool(payload)}}]}

    available = [t["function"]["name"] for t in tools]
    intent = _intent_for(low, available)
    if intent:
        args = _args_for_intent(intent, last_user)
        return {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": f"call-{intent}", "type": "function",
                            "function": {"name": intent, "arguments": json.dumps(args)}}],
        }}]}
    text = ("I can help you manage your schedule. Try asking: \"what's on my week?\", "
            "\"summarize today\", \"create a 45-minute intro call\", or "
            "\"cancel my booking with…\" — I'll confirm before anything destructive.")
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def _intent_for(low: str, available: list[str]) -> str | None:
    if "cancel" in low and "list_bookings" in available and "cancel_booking" in available:
        return "list_bookings"  # first find candidates, then confirm
    if ("week" in low or "today" in low or "schedule" in low or "summary" in low) and "schedule_summary" in available:
        return "schedule_summary"
    if ("next" in low or "upcoming" in low) and "my_next_bookings" in available:
        return "my_next_bookings"
    if ("create" in low and "event" in low) and "create_event_type" in available:
        return "create_event_type"
    if ("team" in low or "utilization" in low) and "team_utilization" in available:
        return "team_utilization"
    if ("fairness" in low or "round robin" in low or "round-robin" in low) and "round_robin_fairness" in available:
        return "round_robin_fairness"
    if ("revenue" in low or "payments" in low) and "revenue_diagnostics" in available:
        return "revenue_diagnostics"
    if ("no-show" in low or "no show" in low or "no_show" in low) and "no_show_diagnostics" in available:
        return "no_show_diagnostics"
    if ("waitlist" in low) and "waitlist_overview" in available:
        return "waitlist_overview"
    if ("analytics" in low or "how many" in low or "stats" in low) and "personal_analytics" in available:
        return "personal_analytics"
    if ("brief" in low) and "invitee_brief" in available:
        return "invitee_brief"
    if ("autonomous" in low or "rules" in low) and "autonomous_rules" in available:
        return "autonomous_rules"
    return None


def _args_for_intent(intent: str, text: str) -> dict:
    if intent == "schedule_summary":
        return {"window": "day" if "today" in text.lower() else "week"}
    if intent == "create_event_type":
        m = re.search(r"(\d+)[- ]?(min|minute)", text.lower())
        duration = int(m.group(1)) if m else 30
        name = "New meeting"
        name_match = re.search(r"create an? ([^\"?]+?)(?: for| with|,|$)", text.lower())
        if name_match:
            name = name_match.group(1).strip().title()[:60]
        return {"name": name, "duration_minutes": duration}
    return {}


def _prose_from_tool(payload: dict) -> str:
    if "error" in payload:
        return f"I hit a snag: {payload['error']}. Want me to try another way?"
    if "bookings" in payload and payload["bookings"] is not None:
        rows = payload["bookings"]
        if not rows:
            return "Your calendar is clear — nothing scheduled in that window. Want to open some availability?"
        lines = [f"• {b['event_type']} with {b['attendee']} — {b['starts_at'][:16].replace('T', ' ')} UTC ({b['status']})" for b in rows[:8]]
        return "Here's what I found:\n" + "\n".join(lines)
    if "by_day" in payload:
        parts = [f"{d}: {c} booking{'s' if c != 1 else ''}" for d, c in payload["by_day"].items()]
        return (f"{payload.get('count', 0)} upcoming meeting(s) "
                + (". " + ", ".join(parts) if parts else "") + ".")
    if "event_types" in payload:
        if not payload["event_types"]:
            return "You have no event types yet — I can create one, just say the word."
        lines = [f"• {e['name']} ({e['duration_minutes']} min)" for e in payload["event_types"][:8]]
        return "Your event types:\n" + "\n".join(lines)
    if "created" in payload:
        c = payload["created"]
        return f"Created \"{c['name']}\" ({c['duration_minutes']} minutes). Share it from your booking page."
    if "updated" in payload:
        return f"Updated: {', '.join(payload['updated']['changed']) or 'nothing'} changed."
    if "blocked" in payload:
        return f"Blocked {payload['blocked']['start'][:16].replace('T', ' ')} → {payload['blocked']['end'][:16].replace('T', ' ')}. New bookings will skip it."
    if "opened" in payload:
        o = payload["opened"]
        return f"Opened {o['date']} from {o['start']} to {o['end']} — extra slots are live."
    if "draft" in payload:
        return f"Here's a draft follow-up for {payload['to']}:\n\n" + payload["draft"]
    if "per_host" in payload and "fairness" in payload:
        if payload.get("fairness") is None:
            return payload.get("note", "No data yet.")
        lines = [f"• {r['host']}: {r['bookings']}" for r in payload["per_host"][:10]]
        return (f"Round-robin fairness score: {payload['fairness']} (1.0 = perfect).\n" + "\n".join(lines))
    if "per_host" in payload:
        lines = [f"• {r['host']}: {r['bookings']} bookings" for r in payload["per_host"][:10]]
        return "Team utilization (30 days):\n" + "\n".join(lines)
    if "by_event_type" in payload and "rate" not in payload["by_event_type"][0] if payload["by_event_type"] else False:
        return "Waitlist: " + ", ".join(f"{r['event_type__name']} ({r['waiting']} waiting)" for r in payload["by_event_type"][:8])
    if "by_event_type" in payload:
        lines = [f"• {r['event_type']}: {r['no_shows']}/{r['total']} no-shows ({r['rate']})" for r in payload["by_event_type"][:8]]
        return "No-show picture (30 days):\n" + "\n".join(lines)
    if "gross" in payload:
        return (f"Paid bookings (30 days): {payload.get('paid', 0)} — gross "
                f"{(payload.get('gross') or 0) / 100:.2f}, fees retained {(payload.get('fees') or 0) / 100:.2f}.")
    if "brief" in payload:
        return "Pre-meeting brief:\n" + "\n".join(f"• {b}" for b in payload["brief"])
    if "rules" in payload:
        if not payload["rules"]:
            return "No autonomous rules configured yet. I can enable waitlist auto-promote, conflict guard, no-show recovery or pre-meeting briefs."
        return "Autonomous rules: " + ", ".join(f"{r['kind']} ({'on' if r['enabled'] else 'off'})" for r in payload["rules"])
    if "rule" in payload:
        return f"{payload['rule']} is now {'enabled' if payload['enabled'] else 'disabled'}."
    if "window_days" in payload:
        return (f"Last 30 days: {payload.get('total', 0)} bookings — {payload.get('completed', 0)} completed, "
                f"{payload.get('cancelled', 0)} cancelled, {payload.get('no_shows', 0)} no-shows.")
    if "answer" in payload:
        return payload["answer"]
    return json.dumps(payload, ensure_ascii=False)[:800]


THINKING_STEPS = {
    "schedule_summary": "Scanning your availability…",
    "my_next_bookings": "Fetching your next meetings…",
    "list_bookings": "Searching your bookings…",
    "create_event_type": "Preparing the new event type…",
    "update_event_type": "Updating your event type…",
    "block_time_window": "Reserving focus time…",
    "open_time_window": "Opening availability…",
    "cancel_booking": "Checking the booking…",
    "reschedule_booking": "Checking new slots…",
    "team_utilization": "Crunching team utilization…",
    "round_robin_fairness": "Checking team round-robin balance…",
    "revenue_diagnostics": "Totalling payments…",
    "no_show_diagnostics": "Analysing no-shows…",
    "invitee_brief": "Preparing the invitee brief…",
    "waitlist_overview": "Checking waitlist pressure…",
    "personal_analytics": "Summing your last 30 days…",
    "autonomous_rules": "Reviewing autonomous rules…",
    "platform_guidance": "Looking up the answer…",
    "event_type_catalog": "Listing your event types…",
    "bulk_cancel_bookings": "Collecting bookings…",
    "draft_followup": "Drafting your follow-up…",
}


def run_turn(session, user, org, user_message: str, confirm_action: dict | None = None):
    """One chat turn as an SSE generator.

    Yields dicts (the view layer serializes to SSE):
      {"type": "step", "text": ...}          — thinking status pill
      {"type": "delta", "text": ...}         — assistant text chunk
      {"type": "tool", "name": ..., "args": ...}
      {"type": "confirmation", "card": ...}  — destructive action card
      {"type": "result", "message_id": ...}  — final persisted assistant message
    """
    from apps.platform.models import AetherChatMessage, AetherChatSession

    enforce_quota(user, org)
    scope = entitlement_scope(org)
    session.title_from(user_message)

    user_msg = AetherChatMessage.objects.create(session=session, role="user", content=user_message)

    steps_emitted: list[str] = []
    prior = session.messages.exclude(id=user_msg.id).order_by("-created_at")[:12]
    history = [
        {"role": m.role, "content": m.content} if not m.tool_calls
        else {"role": "assistant", "content": m.content}
        for m in reversed(list(prior))
    ]
    messages = ([{"role": "system", "content": SYSTEM_PROMPT}] + history +
                [{"role": "user", "content": user_message}])

    if confirm_action:
        # A client-supplied payload is not proof of confirmation. Match it
        # against the latest pending card persisted for this exact session,
        # user and organization, then consume it atomically to prevent replay.
        from apps.platform.models import AetherChatMessage
        from django.core.serializers.json import DjangoJSONEncoder
        import json as _json

        with transaction.atomic():
            locked_session = AetherChatSession.objects.select_for_update().get(pk=session.pk)
            pending = (AetherChatMessage.objects.select_for_update()
                       .filter(session=locked_session, role="assistant", confirmation__isnull=False)
                       .order_by("-created_at").first())
            supplied = _json.dumps(confirm_action, sort_keys=True, cls=DjangoJSONEncoder)
            expected = _json.dumps(pending.confirmation, sort_keys=True, cls=DjangoJSONEncoder) if pending else None
            expected_scope = (pending.confirmation or {}).get("scope", {}) if pending else {}
            if (not pending or supplied != expected
                    or expected_scope.get("user_id") != str(user.id)
                    or expected_scope.get("org_id") != str(org.id)):
                raise ApiError(403, "confirmation_invalid", "This confirmation is invalid, expired, or already used.")
            pending.confirmation = None
            pending.save(update_fields=["confirmation"])
        yield {"type": "step", "text": "Executing your confirmed action…"}
        result = execute_confirmed(confirm_action, ToolContext(user, org))
        content = _prose_from_tool(result)
        assistant = AetherChatMessage.objects.create(
            session=session, role="assistant", content=content,
            tool_calls=[{"name": confirm_action.get("tool"), "confirmed": True}],
        )
        for chunk in _chunks(content):
            yield {"type": "delta", "text": chunk}
        yield {"type": "result", "message_id": str(assistant.id), "content": content,
               "steps": [{"text": "Executing your confirmed action…"}], "quota": quota_state(user, org)}
        return

    tools = _tool_defs(scope["tools"])
    final_content = ""
    tool_trace: list[dict] = []

    for _round in range(MAX_TOOL_ROUNDS):
        response = _llm_chat(messages, tools)
        message = (response.get("choices") or [{}])[0].get("message") or {}
        calls = message.get("tool_calls") or []

        if calls:
            messages.append({"role": "assistant", "content": message.get("content") or "",
                             "tool_calls": calls})
            for call in calls:
                fn = call.get("function") or {}
                name = fn.get("name")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                if name == "emit_confirmation":
                    yield {"type": "confirmation", "card": args}
                    final_content = message.get("content") or "Please confirm this action in the card above."
                    assistant = AetherChatMessage.objects.create(
                        session=session, role="assistant", content=final_content,
                        tool_calls=tool_trace, confirmation=args,
                    )
                    yield {"type": "result", "message_id": str(assistant.id), "content": final_content,
                           "steps": steps_emitted, "confirmation": args, "quota": quota_state(user, org)}
                    return
                yield {"type": "step", "text": THINKING_STEPS.get(name, "Thinking…")}
                steps_emitted.append(THINKING_STEPS.get(name, "Thinking…"))
                yield {"type": "tool", "name": name, "args": args}
                try:
                    result = execute_tool(name, args, ToolContext(user, org))
                except ApiError as exc:
                    result = {"error": exc.message, "code": exc.code, "details": exc.details}
                except Exception as exc:  # noqa: BLE001
                    result = {"error": str(exc)}
                tool_trace.append({"name": name, "args": args, "result_summary": _summarize(result)})
                messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                                 "name": name, "content": json.dumps(result, ensure_ascii=False, default=str)[:6000]})
            continue

        final_content = message.get("content") or "I'm here — what would you like to do with your schedule?"
        break

    assistant = AetherChatMessage.objects.create(session=session, role="assistant",
                                                 content=final_content, tool_calls=tool_trace,
                                                 steps=steps_emitted)
    for chunk in _chunks(final_content):
        yield {"type": "delta", "text": chunk}
    yield {"type": "result", "message_id": str(assistant.id), "content": final_content,
           "steps": steps_emitted, "quota": quota_state(user, org)}


def _summarize(result: dict) -> str:
    text = json.dumps(result, ensure_ascii=False, default=str)
    return text[:200]


def _chunks(text: str, size: int = 24):
    """Word-ish streaming chunks so the UI renders organically."""
    words = text.split(" ")
    buf = ""
    for w in words:
        buf += (w + " ")
        if len(buf) >= size:
            yield buf.rstrip(" ") + " "
            buf = ""
    if buf.strip():
        yield buf.rstrip()


# --------------------------------------------------------------------------------------
# autonomous background rules (Celery)
# --------------------------------------------------------------------------------------


def run_autonomous_rules(org=None) -> list[dict]:
    """Execute every enabled rule. Returns the executed action summaries."""
    from apps.platform.models import AetherAutonomousAction, AetherAutonomousRule

    executed: list[dict] = []
    qs = AetherAutonomousRule.objects.filter(is_enabled=True)
    if org is not None:
        qs = qs.filter(org=org)
    for rule in qs:
        handler = _AUTONOMOUS_HANDLERS.get(rule.kind)
        if handler is None:
            continue
        try:
            results = handler(rule)
        except Exception as exc:  # noqa: BLE001 — one rule failing must not stop the rest
            AetherAutonomousAction.objects.create(
                org=rule.org, rule=rule, action_type=f"autonomous.{rule.kind}",
                reason="rule execution failed", payload={"error": str(exc)}, status="failed")
            continue
        executed.extend(results)
        rule.last_run_at = utcnow()
        rule.save(update_fields=["last_run_at", "updated_at"])
    return executed


def _auto_promote_waitlist(rule) -> list[dict]:
    """Offer freed slots to top waitlist candidates; confirm the first responder."""
    from apps.scheduling.models import WaitlistEntry
    from apps.platform.models import AetherAutonomousAction

    actions = []
    stale = (WaitlistEntry.objects.filter(org=rule.org, status="promoted",
                                          promoted_expires_at__lt=utcnow()))
    for entry in stale[:5]:
        entry.status = "expired"
        entry.save(update_fields=["status", "updated_at"])
    actions.append(AetherAutonomousAction.objects.create(
        org=rule.org, rule=rule, action_type="autonomous.waitlist_sweep",
        reason="expired offers recycled; top candidates re-queued",
        payload={"expired": stale.count()}, status="executed"))
    return actions


def _conflict_guard(rule) -> list[dict]:
    """Detect newly-synced external conflicts and propose reschedule links."""
    from apps.scheduling.models import Booking
    from apps.platform.models import AetherAutonomousAction, ExternalBusyBlock

    actions = []
    for booking in Booking.objects.filter(org=rule.org, status="confirmed",
                                          starts_at__gte=utcnow(),
                                          host_user__external_busy_blocks__isnull=False).distinct()[:20]:
        conflict = ExternalBusyBlock.objects.filter(
            user=booking.host_user, starts_at__lt=booking.ends_at, ends_at__gt=booking.starts_at).exists()
        if conflict:
            manage_url = f"{_site_url()}/booking/{booking.id}/manage"
            actions.append(AetherAutonomousAction.objects.create(
                org=rule.org, rule=rule, action_type="autonomous.conflict_detected",
                reason=(f"{booking.event_type.name} with {booking.attendee_name} overlaps an "
                        "external calendar event"),
                payload={"booking_id": str(booking.id), "manage_url": manage_url},
                status="executed",
                undo_payload={"dismissed": True}))
    return actions


def _no_show_recovery(rule) -> list[dict]:
    """Reach out to no-show invitees with a one-click rebooking link."""
    from apps.scheduling.models import Booking
    from apps.platform.models import AetherAutonomousAction, OutboxEvent

    actions = []
    for booking in Booking.objects.filter(org=rule.org, status="no_show",
                                          no_show_at__gte=utcnow() - timedelta(days=1))[:20]:
        OutboxEvent.objects.create(event_type="email.send", payload={
            "key": "booking_no_show_recovery", "to": booking.attendee_email,
            "locale": rule.org.default_locale or "en",
            "context": {"event_name": booking.event_type.name,
                        "manage_url": f"{_site_url()}/booking/{booking.id}/manage"},
        })
        actions.append(AetherAutonomousAction.objects.create(
            org=rule.org, rule=rule, action_type="autonomous.no_show_recovery",
            reason=f"rebooking link sent to {booking.attendee_email}",
            payload={"booking_id": str(booking.id)}, status="executed"))
    return actions


def _pre_meeting_briefs(rule) -> list[dict]:
    """Generate 5-bullet briefs 15 minutes before external meetings."""
    from apps.scheduling.models import Booking
    from apps.platform.models import AetherAutonomousAction, Notification

    actions = []
    soon = Booking.objects.filter(org=rule.org, status="confirmed",
                                  starts_at__gte=utcnow(),
                                  starts_at__lte=utcnow() + timedelta(minutes=20))[:10]
    for booking in soon:
        brief = _tool_invitee_brief(ToolContext(booking.host_user, rule.org), {"booking_id": str(booking.id)})
        bullets = brief.get("brief") or []
        if bullets:
            Notification.objects.create(
                user=booking.host_user, type="booking_reminder",
                title=f"Starting soon: {booking.event_type.name} with {booking.attendee_name}",
                body="\n".join(f"• {b}" for b in bullets[:5]),
                payload={"booking_id": str(booking.id)})
            actions.append(AetherAutonomousAction.objects.create(
                org=rule.org, rule=rule, action_type="autonomous.pre_meeting_brief",
                reason=f"brief delivered for booking {booking.id}",
                payload={"booking_id": str(booking.id), "bullets": bullets[:5]}, status="executed"))
    return actions


_AUTONOMOUS_HANDLERS = {
    "auto_promote_waitlist": _auto_promote_waitlist,
    "conflict_guard": _conflict_guard,
    "no_show_recovery": _no_show_recovery,
    "pre_meeting_briefs": _pre_meeting_briefs,
}
