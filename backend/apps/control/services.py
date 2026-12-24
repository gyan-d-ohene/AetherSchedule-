"""Operator business logic for the control plane.

Everything the AI can do, and everything the console screens do, goes through
this module — one implementation, one audit trail. The AI never talks to the
ORM directly: it proposes ControlAiAction rows that are executed HERE.
"""
from __future__ import annotations

import csv
import io
from datetime import timedelta

from django.db.models import Count, Q

from aether_shared.utils import utcnow

from core.api import ApiError

from apps.control.models import ControlAiAction

# --------------------------------------------------------------------------------------
# operator actions (shared by console endpoints AND the AI executor)
# --------------------------------------------------------------------------------------

# kind -> (risk level, human label)
ACTION_CATALOG: dict[str, dict] = {
    "set_org_plan":       {"risk": 2, "label": "Update legacy organization classification", "args": ["org_id", "plan"]},
    "suspend_org":        {"risk": 3, "label": "Suspend organization",     "args": ["org_id", "reason"]},
    "activate_org":       {"risk": 3, "label": "Reactivate organization",  "args": ["org_id"]},
    "disable_user":       {"risk": 2, "label": "Suspend user account",     "args": ["user_id", "reason"]},
    "enable_user":        {"risk": 1, "label": "Reinstate user account",   "args": ["user_id"]},
    "force_logout_user":  {"risk": 2, "label": "Revoke all user sessions", "args": ["user_id"]},
    "cancel_booking":     {"risk": 1, "label": "Cancel a booking",         "args": ["booking_id", "reason"]},
    "set_feature_flag":   {"risk": 1, "label": "Toggle a feature flag",    "args": ["key", "is_enabled_globally"]},
    "update_system_setting": {"risk": 2, "label": "Change a platform setting", "args": ["key", "value"]},
    "mark_payment_paid":  {"risk": 1, "label": "Mark a payment as paid",   "args": ["payment_id"]},
}


def _get_org(org_id):
    from apps.orgs.models import Organization

    org = Organization.objects.filter(id=org_id).first()
    if not org:
        raise ApiError(404, "org_not_found", "Organization not found.")
    return org


def _get_user(user_id):
    from apps.accounts.models import User

    user = User.objects.filter(id=user_id).first()
    if not user:
        raise ApiError(404, "user_not_found", "User not found.")
    return user


def execute_action(kind: str, args: dict, *, actor_user, request=None, via: str = "console") -> dict:
    """Run a mutating operator action. Returns a JSON-serializable result."""
    from apps.accounts.models import User, UserSession
    from apps.orgs.models import Organization
    from apps.scheduling.models import Booking
    from core.audit import audit

    if kind not in ACTION_CATALOG:
        raise ApiError(400, "unknown_action", f"Unknown action kind: {kind}")
    actor_id = str(actor_user.id) if actor_user else None

    if kind == "set_org_plan":
        # Retained for compatibility with older console clients. Plan assignment
        # is not performed by this operational action.
        org = _get_org(args.get("org_id"))
        return {"org": org.slug, "plan_from": org.plan, "plan_to": org.plan,
                "note": "Plan assignment is not available through this action."}

    if kind == "suspend_org":
        org = _get_org(args.get("org_id"))
        if org.status == "suspended":
            return {"org": org.slug, "status": "suspended", "unchanged": True}
        org.status = "suspended"
        org.save(update_fields=["status", "updated_at"])
        # kill every session of every member — suspension must bite immediately
        member_ids = list(org.memberships.values_list("user_id", flat=True))
        UserSession.objects.filter(user_id__in=member_ids, revoked_at__isnull=True).update(revoked_at=utcnow())
        audit("ctl.org_suspended" if via == "console" else "ai.action.org_suspended",
              actor_id=actor_id, target_type="org", target_id=str(org.id),
              metadata={"slug": org.slug, "reason": args.get("reason") or "unspecified", "via": via}, request=request)
        return {"org": org.slug, "status": org.status, "sessions_revoked": len(member_ids)}

    if kind == "activate_org":
        org = _get_org(args.get("org_id"))
        org.status = "active"
        org.save(update_fields=["status", "updated_at"])
        audit("ctl.org_activated" if via == "console" else "ai.action.org_activated",
              actor_id=actor_id, target_type="org", target_id=str(org.id),
              metadata={"slug": org.slug, "via": via}, request=request)
        return {"org": org.slug, "status": org.status}

    if kind == "disable_user":
        user = _get_user(args.get("user_id"))
        if user.is_platform_admin:
            raise ApiError(400, "cannot_disable_operator", "Operators cannot be disabled by the AI. Do it manually.")
        user.is_suspended = True
        user.suspended_at = utcnow()
        user.suspension_reason = args.get("reason") or "operator_action"
        user.save(update_fields=["is_suspended", "suspended_at", "suspension_reason"])
        UserSession.objects.filter(user_id=user.id, revoked_at__isnull=True).update(revoked_at=utcnow())
        audit("ctl.user_suspended" if via == "console" else "ai.action.user_suspended",
              actor_id=actor_id, target_type="user", target_id=str(user.id),
              metadata={"email": user.email, "via": via}, request=request)
        return {"user": user.email, "suspended": True}

    if kind == "enable_user":
        user = _get_user(args.get("user_id"))
        user.is_suspended = False
        user.suspended_at = None
        user.suspension_reason = ""
        user.save(update_fields=["is_suspended", "suspended_at", "suspension_reason"])
        audit("ctl.user_reinstated" if via == "console" else "ai.action.user_reinstated",
              actor_id=actor_id, target_type="user", target_id=str(user.id),
              metadata={"email": user.email, "via": via}, request=request)
        return {"user": user.email, "suspended": False}

    if kind == "force_logout_user":
        user = _get_user(args.get("user_id"))
        n = UserSession.objects.filter(user_id=user.id, revoked_at__isnull=True).update(revoked_at=utcnow())
        audit("ctl.user_sessions_revoked" if via == "console" else "ai.action.user_sessions_revoked",
              actor_id=actor_id, target_type="user", target_id=str(user.id),
              metadata={"email": user.email, "sessions": n, "via": via}, request=request)
        return {"user": user.email, "sessions_revoked": n}

    if kind == "cancel_booking":
        booking = Booking.objects.filter(id=args.get("booking_id")).first()
        if not booking:
            raise ApiError(404, "booking_not_found", "Booking not found.")
        if booking.status in ("cancelled", "completed"):
            return {"booking": str(booking.id), "status": booking.status, "unchanged": True}
        previous = booking.status
        booking.status = "cancelled"
        booking.cancelled_at = getattr(booking, "cancelled_at", None) or utcnow()
        booking.cancellation_reason = args.get("reason") or "operator_action"
        booking.save(update_fields=["status", "cancelled_at", "cancellation_reason"])
        audit("ctl.booking_cancelled" if via == "console" else "ai.action.booking_cancelled",
              actor_id=actor_id, target_type="booking", target_id=str(booking.id),
              metadata={"previous_status": previous, "via": via}, request=request)
        return {"booking": str(booking.id), "status": "cancelled", "previous": previous}

    if kind == "set_feature_flag":
        from apps.platform.models import FeatureFlag

        key = args.get("key") or ""
        flag = FeatureFlag.objects.filter(key=key).first()
        if not flag:
            raise ApiError(404, "flag_not_found", f"Feature flag '{key}' not found.")
        flag.is_enabled_globally = bool(args.get("is_enabled_globally", flag.is_enabled_globally))
        flag.save(update_fields=["is_enabled_globally", "updated_at"])
        audit("ctl.flag_changed" if via == "console" else "ai.action.flag_changed",
              actor_id=actor_id, target_type="feature_flag", target_id=flag.key,
              metadata={"enabled": flag.is_enabled_globally, "via": via}, request=request)
        return {"flag": flag.key, "enabled": flag.is_enabled_globally}

    if kind == "update_system_setting":
        from apps.platform.services.settings_service import get_setting, set_setting

        key = args.get("key") or ""
        if not key or len(key) > 64:
            raise ApiError(400, "invalid_key", "Setting key must be 1-64 chars.")
        old = get_setting(key)
        set_setting(key, args.get("value"))
        audit("ctl.setting_changed" if via == "console" else "ai.action.setting_changed",
              actor_id=actor_id, target_type="system_setting", target_id=key,
              metadata={"via": via}, request=request)
        return {"key": key, "from": old, "to": args.get("value")}

    if kind == "mark_payment_paid":
        payment = PaymentRecord.objects.filter(id=args.get("payment_id")).first()
        if not payment:
            raise ApiError(404, "payment_not_found", "Payment record not found.")
        if payment.status == "paid":
            return {"payment": str(payment.id), "status": "paid", "unchanged": True}
        payment.status = "paid"
        payment.save(update_fields=["status", "updated_at"])
        audit("ctl.payment_marked_paid" if via == "console" else "ai.action.payment_marked_paid",
              actor_id=actor_id, target_type="payment", target_id=str(payment.id),
              metadata={"via": via}, request=request)
        return {"payment": str(payment.id), "status": "paid"}

    raise ApiError(400, "unknown_action", f"Unknown action kind: {kind}")


# --------------------------------------------------------------------------------------
# BI — metric registry powering the report builder
# --------------------------------------------------------------------------------------

def _window(days: int) -> tuple:
    to = utcnow()
    return to - timedelta(days=days), to


def report_types() -> list[dict]:
    return [
        {"key": "bookings_by_day", "label": "Bookings per day", "columns": ["bucket", "total", "confirmed", "cancelled"]},
        {"key": "signups_by_day", "label": "New users per day", "columns": ["bucket", "count"]},
        {"key": "orgs_by_day", "label": "New organizations per day", "columns": ["bucket", "count"]},
        {"key": "bookings_by_org", "label": "Bookings by organization", "columns": ["org", "slug", "bookings"]},
        {"key": "bookings_by_event_type", "label": "Bookings by event type", "columns": ["event_type", "bookings"]},
        {"key": "security_events", "label": "Security events", "columns": ["created_at", "action", "ip", "actor_email"]},
        {"key": "audit_actions", "label": "Top audit actions", "columns": ["action", "count"]},
        {"key": "no_show_leaders", "label": "Highest no-show rates", "columns": ["org", "slug", "no_shows", "decided", "rate_pct"]},
    ]


def run_report(report_type: str, range_days: int = 30, filters: dict | None = None) -> list[dict]:
    """Execute a metric query. Every report returns a list of row dicts."""
    filters = filters or {}
    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.platform.models import AuditLog
    from apps.scheduling.models import Booking, EventType

    start, end = _window(int(range_days))
    iso_start, iso_end = start.isoformat(), end.isoformat()

    if report_type == "bookings_by_day":
        from apps.platform.services.analytics import booking_trends

        return [
            {"bucket": r["bucket"], "total": r["bookings"], "confirmed": r["confirmed"],
             "cancelled": r["cancelled"]}
            for r in booking_trends(filters.get("org"), start, end)
        ]
    if report_type == "signups_by_day":
        from apps.platform.services.analytics import user_growth

        return [{"bucket": r["bucket"], "count": r["new_users"]} for r in user_growth(start, end)]
    if report_type == "orgs_by_day":
        from apps.platform.services.analytics import org_growth

        return [{"bucket": r["bucket"], "count": r["new_orgs"]} for r in org_growth(start, end)]
    if report_type == "bookings_by_org":
        qs = (Booking.objects.filter(created_at__gte=iso_start, created_at__lt=iso_end)
              .values("org_id").annotate(bookings=Count("id")))
        orgs = {str(o.id): (o.name, o.slug) for o in Organization.objects.all()}
        rows = []
        for r in qs:
            name, slug = orgs.get(str(r["org_id"]), ("(deleted)", "-"))
            rows.append({"org": name, "slug": slug, "bookings": r["bookings"]})
        return sorted(rows, key=lambda r: -r["bookings"])[:50]
    if report_type == "bookings_by_event_type":
        qs = (Booking.objects.filter(created_at__gte=iso_start, created_at__lt=iso_end)
              .values("event_type_id").annotate(bookings=Count("id")))
        names = {str(e.id): e.name for e in EventType.objects.all()}
        rows = [{"event_type": names.get(str(r["event_type_id"]), "(deleted)"), "bookings": r["bookings"]} for r in qs]
        return sorted(rows, key=lambda r: -r["bookings"])[:50]
    if report_type == "security_events":
        qs = AuditLog.objects.filter(action="security.event", created_at__gte=iso_start).order_by("-created_at")[:500]
        return [{"created_at": a.created_at.isoformat(), "action": a.action, "ip": a.ip or "",
                 "actor_email": a.actor_user.email if a.actor_user else ""} for a in qs]
    if report_type == "audit_actions":
        qs = (AuditLog.objects.filter(created_at__gte=iso_start).values("action").annotate(count=Count("id"))
              .order_by("-count")[:50])
        return [{"action": r["action"], "count": r["count"]} for r in qs]
    if report_type == "no_show_leaders":
        orgs = Organization.objects.filter(deleted_at__isnull=True)[:500]
        rows = []
        for o in orgs:
            decided = Booking.objects.filter(
                org=o, starts_at__gte=iso_start,
                status__in=("completed", "cancelled", "no_show"),
            ).count()
            no_shows = Booking.objects.filter(org=o, starts_at__gte=iso_start, status="no_show").count()
            if decided >= 5:
                rows.append({"org": o.name, "slug": o.slug, "no_shows": no_shows,
                             "decided": decided, "rate_pct": round(no_shows / decided * 100, 1)})
        return sorted(rows, key=lambda r: -r["rate_pct"])[:20]
    if report_type == "user_directory":
        rows = []
        for u in User.objects.filter(created_at__gte=iso_start)[:200]:
            rows.append({"email": u.email, "full_name": u.full_name or "", "created_at": u.created_at.isoformat()})
        return rows
    raise ApiError(400, "unknown_report", f"Unknown report type: {report_type}")


def report_to_csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


# --------------------------------------------------------------------------------------
# platform overview (BI landing)
# --------------------------------------------------------------------------------------

def platform_overview() -> dict:
    """Everything the console landing page renders in one round trip."""
    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.platform.models import AuditLog, OutboxEvent
    from apps.scheduling.models import Booking, EventType
    from core.health import full_health

    start30, end = _window(30)
    start7 = end - timedelta(days=7)
    start24 = end - timedelta(days=1)

    _, health = full_health()
    from core.ratelimit import redis_client

    try:
        queue_depth = redis_client().llen("celery")
    except Exception:  # noqa: BLE001
        queue_depth = None

    # API call volume is strictly the LAST 24h (never an all-time count), and
    # stays graceful when the devplatform tables are empty or not migrated.
    try:
        from apps.devplatform.models import ApiRequestLog

        api_calls_24h = ApiRequestLog.objects.filter(created_at__gte=start24).count()
    except Exception:  # noqa: BLE001
        api_calls_24h = 0

    # The overview reports operational activity rather than billing analytics.
    kpis = {
        "users_total": User.objects.filter(is_active=True).count(),
        "users_new_30d": User.objects.filter(created_at__gte=start30.isoformat()).count(),
        "orgs_active": Organization.objects.filter(status="active", deleted_at__isnull=True).count(),
        "orgs_new_30d": Organization.objects.filter(created_at__gte=start30.isoformat()).count(),
        "orgs_suspended": Organization.objects.filter(status="suspended").count(),
        "bookings_total": Booking.objects.filter(created_at__gte=start30.isoformat()).exclude(status="hold").count(),
        "bookings_upcoming": Booking.objects.filter(starts_at__gte=utcnow(), status__in=("pending_approval", "confirmed", "pending_payment")).count(),
        "event_types_total": EventType.objects.filter(deleted_at__isnull=True).count(),
        "plan": "standard",
        "security_events_7d": AuditLog.objects.filter(action="security.event", created_at__gte=start7.isoformat()).count(),
        "failed_logins_24h": AuditLog.objects.filter(action="auth.login_failed", created_at__gte=start24.isoformat()).count(),
        "api_calls_24h": api_calls_24h,
        "ai_actions_pending": ControlAiAction.objects.filter(status="proposed").count(),
    }

    recent_signups = [
        {"email": u.email, "full_name": u.full_name or "", "created_at": u.created_at.isoformat()}
        for u in User.objects.order_by("-created_at")[:8]
    ]
    recent_bookings = [
        {"id": str(b.id), "attendee": b.attendee_name, "starts_at": b.starts_at.isoformat(),
         "status": b.status, "org": b.org.slug if b.org else ""}
        for b in Booking.objects.select_related("org").order_by("-created_at")[:8]
    ]
    recent_audit = [
        {"id": a.id, "action": a.action, "actor": a.actor_user.email if a.actor_user else "",
         "target": f"{a.target_type}:{a.target_id}", "created_at": a.created_at.isoformat()}
        for a in AuditLog.objects.select_related("actor_user").order_by("-created_at")[:10]
    ]

    return {
        "kpis": kpis,
        "system_health": {"status": health.get("status"), "components": health.get("components", {})},
        "celery_queue_depth": queue_depth,
        "outbox_pending": OutboxEvent.objects.filter(status="pending").count(),
        "recent_signups": recent_signups,
        "recent_bookings": recent_bookings,
        "recent_audit": recent_audit,
    }
