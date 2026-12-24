"""Context helpers for the platform-admin index page (apps.control.admin_site)."""
from __future__ import annotations

from django.db.models import Count, Q
from django.urls import NoReverseMatch, reverse

from apps.control.permissions import role_of_user, scopes_for_role
from aether_shared.utils import utcnow


def _window(days: int):
    end = utcnow()
    return end.replace(microsecond=0), end


def index_stats(request):
    """KPI tiles + quick links rendered above the model list on the index."""
    from apps.accounts.models import User
    from apps.orgs.models import Organization
    from apps.platform.models import AuditLog, OutboxEvent
    from apps.scheduling.models import Booking
    from apps.control.models import ControlAiAction

    start24, end = _window(1)
    start7 = end - __import__("datetime").timedelta(days=7)
    kpis = []
    try:
        kpis = [
            ("Active users", User.objects.filter(is_active=True).count()),
            ("Active orgs", Organization.objects.filter(status="active").count()),
            ("Bookings (7d)", Booking.objects.filter(created_at__gte=start7.isoformat()).count()),
            ("Failed logins (24h)", AuditLog.objects.filter(
                action="auth.login_failed", created_at__gte=start24.isoformat()).count()),
            ("AI actions pending", ControlAiAction.objects.filter(status="proposed").count()),
            ("Outbox pending", OutboxEvent.objects.filter(status="pending").count()),
        ]
    except Exception:  # noqa: BLE001 — index must render even before migrations
        kpis = []

    ops_pages = [
        ("Overview", "admin:ops-overview", "health.view", "BI landing page, KPIs, queue depth"),
        ("Reports", "admin:ops-reports", "reports.view", "Run, save and export BI reports"),
        ("Configuration", "admin:ops-configuration", "env.manage", ".env dashboard, providers, secrets"),
        ("Security", "admin:ops-security", "env.manage", "Kill switches, rotation, emergency unlock"),
        ("Health", "admin:ops-health", "health.view", "Component probes (DB, Redis, engine, Celery)"),
        ("AI console", "admin:ops-ai", "ai.use", "Copilot threads and proposed actions"),
        ("Operators", "admin:ops-operators", "operators.manage", "Platform staff and roles"),
        ("Developer platform", "admin:ops-devplatform", "devplatform.moderate", "App reviews, incidents, anomalies"),
        ("Global search", "admin:ops-search", None, "Users, orgs, bookings, keys"),
    ]
    role = role_of_user(request.user)
    scopes = set(scopes_for_role(role))

    visible = []
    for label, url_name, needed, desc in ops_pages:
        if needed is None or needed in scopes:
            try:
                url = reverse(url_name)
            except NoReverseMatch:
                continue
            visible.append({"label": label, "url": url, "description": desc})

    recent_signups, recent_bookings, recent_audit = [], [], []
    try:
        from apps.orgs.models import Organization
        from apps.platform.models import AuditLog

        recent_signups = [
            {"email": u.email, "created_at": u.created_at}
            for u in User.objects.order_by("-created_at")[:8]
        ]
        recent_bookings = [
            {"attendee": b.attendee_name, "org": b.org.slug if b.org else "",
             "status": b.status, "starts_at": b.starts_at}
            for b in Booking.objects.select_related("org").order_by("-created_at")[:8]
        ]
        recent_audit = [
            {"action": a.action, "actor": a.actor_user.email if a.actor_user else "",
             "created_at": a.created_at}
            for a in AuditLog.objects.select_related("actor_user").order_by("-created_at")[:10]
        ]
    except Exception:  # noqa: BLE001 — index renders even before migrations
        pass

    return {"ops_kpis": kpis, "ops_pages": visible, "aether_role": role,
            "aether_scopes": sorted(scopes),
            "recent_signups": recent_signups, "recent_bookings": recent_bookings,
            "recent_audit": recent_audit}
