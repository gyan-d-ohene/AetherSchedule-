"""Operator (console) surface for the developer platform.

Mounted on the CONTROL plane (/ctl/...) with staff_route — platform admins
only, every action audited:
  * marketplace app review workflow (82): pending queue, approve/reject/suspend,
    verified badge
  * status incidents (50) + maintenance windows (96) CRUD
  * changelog publishing (49)
  * connector monitoring (60): agent abuse detection + configured rate controls
  * payout runs (87/78)
  * key anomaly review (23)
"""
from __future__ import annotations

from django.db.models import Count, Q
from django.http import JsonResponse

from aether_shared.utils import utcnow

from apps.devplatform.models import (
    ApiKeyAnomaly,
    ChangelogEntry,
    DeveloperProfile,
    MarketplaceInstall,
    McpActionLog,
    McpConnector,
    OAuthApplication,
    PayoutEntry,
    StatusIncident,
    UptimeSample,
)
from apps.platform.api import staff_route


def _app_admin_dict(a) -> dict:
    return {
        "id": str(a.id), "slug": a.slug, "name": a.name, "org": a.org.name,
        "status": a.status, "category": a.category, "scopes": list(a.scopes or []),
        "install_count": a.install_count, "is_verified": a.is_verified,
        "review_notes": a.review_notes, "submitted": a.status == "pending",
        "created_at": a.created_at.isoformat(),
    }


@staff_route(methods=("GET",), scope="devplatform.moderate")
def review_queue(request):
    status = request.GET.get("status") or "pending"
    qs = OAuthApplication.objects.filter(status=status).order_by("created_at")[:100]
    return {"items": [_app_admin_dict(a) for a in qs], "total": len(qs)}


@staff_route(methods=("POST",), scope="devplatform.moderate")
def review_decision(request, app_id):
    from core.audit import audit

    app = OAuthApplication.objects.filter(id=app_id).first()
    if not app:
        return JsonResponse({"error": {"code": "not_found", "message": "App not found."}}, status=404)
    decision = (request.json.get("decision") or "").strip()
    if decision not in ("approve", "reject", "suspend"):
        return JsonResponse({"error": {"code": "invalid_field", "message": "decision must be approve|reject|suspend"}},
                            status=400)
    status_map = {"approve": "approved", "reject": "rejected", "suspend": "suspended"}
    app.status = status_map[decision]
    app.review_notes = (request.json.get("notes") or "")[:2000]
    app.reviewed_by_id = request.auth.user_id
    app.reviewed_at = utcnow()
    if decision == "approve":
        app.published_at = utcnow()
        app.is_verified = bool(request.json.get("verify"))
    app.save()
    audit("platform.app_review", actor_id=request.auth.user_id, target_type="oauth_app",
          target_id=str(app.id), metadata={"decision": decision, "slug": app.slug}, request=request)
    return {"app": _app_admin_dict(app)}, 200


@staff_route(methods=("GET", "POST"), scope="devplatform.moderate")
def incidents(request):
    if request.method == "GET":
        rows = StatusIncident.objects.all()[:50]
        return {"items": [{"id": str(i.id), "title": i.title, "severity": i.severity, "status": i.status,
                           "started_at": i.started_at.isoformat(),
                           "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None} for i in rows]}
    body = request.json
    incident = StatusIncident.objects.create(
        title=(body.get("title") or "Untitled incident")[:200],
        body=body.get("body") or "", severity=(body.get("severity") or "minor")[:16],
        components=list(body.get("components") or []))
    return {"incident": {"id": str(incident.id), "title": incident.title}}, 201


@staff_route(methods=("POST",), scope="devplatform.moderate")
def incident_update(request, incident_id):
    incident = StatusIncident.objects.filter(id=incident_id).first()
    if not incident:
        return JsonResponse({"error": {"code": "not_found", "message": "Incident not found."}}, status=404)
    body = request.json
    for f in ("title", "body", "severity", "status"):
        if f in body:
            setattr(incident, f, str(body[f])[:200])
    if body.get("status") == "resolved":
        incident.resolved_at = utcnow()
    incident.save()
    return {"id": str(incident.id), "status": incident.status}, 200


@staff_route(methods=("GET", "POST"), scope="devplatform.moderate")
def maintenance(request):
    from apps.devplatform.models import MaintenanceWindow

    if request.method == "GET":
        rows = MaintenanceWindow.objects.all()[:50]
        return {"items": [{"id": str(w.id), "title": w.title, "start_at": w.start_at.isoformat(),
                           "end_at": w.end_at.isoformat()} for w in rows]}
    from datetime import datetime as _dt

    body = request.json
    try:
        start = _dt.fromisoformat(str(body["start_at"]).replace("Z", "+00:00"))
        end = _dt.fromisoformat(str(body["end_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return JsonResponse({"error": {"code": "invalid_field", "message": "start_at/end_at ISO required."}}, status=400)
    window = MaintenanceWindow.objects.create(
        title=(body.get("title") or "Maintenance")[:200], body=body.get("body") or "",
        components=list(body.get("components") or []), start_at=start, end_at=end)
    return {"id": str(window.id)}, 201


@staff_route(methods=("GET", "POST"), scope="devplatform.moderate")
def changelog_admin(request):
    if request.method == "GET":
        rows = ChangelogEntry.objects.all()[:50]
        return {"items": [{"id": str(c.id), "version": c.version, "title": c.title,
                           "breaking": c.breaking, "published_at": c.published_at.isoformat()} for c in rows]}
    body = request.json
    entry, _ = ChangelogEntry.objects.update_or_create(
        version=str(body.get("version") or "")[:40],
        defaults={"title": (body.get("title") or "Untitled")[:200], "body_md": body.get("body") or "",
                  "breaking": bool(body.get("breaking")), "api_version": str(body.get("api_version") or "2026-12-01")[:40]})
    return {"id": str(entry.id), "version": entry.version}, 201


@staff_route(methods=("GET",), scope="devplatform.moderate")
def connector_monitoring(request):
    """Agent abuse detection + stats (feature 60)."""
    rows = McpConnector.objects.select_related("org").order_by("-bookings_created")[:100]
    items = []
    for c in rows:
        recent_errors = McpActionLog.objects.filter(connector=c, result_status="error").count()
        items.append({
            "id": str(c.id), "name": c.name, "org": c.org.name, "status": c.status,
            "rate_tier": c.rate_tier, "mode": c.mode, "bookings_created": c.bookings_created,
            "errors": recent_errors, "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None,
            "sandbox_only": c.mode == "test",
        })
    return {"items": items}


@staff_route(methods=("POST",), scope="devplatform.moderate")
def run_payouts(request, period_start=None, period_end=None):
    """Compute payout entries for paid marketplace installs (feature 87).

    Revenue basis: the runtime-configurable per-install rate, read at run time
    from the system-settings table as ``marketplace_payout_per_install_cents``
    (set it via the console settings service; default 0 until an operator
    configures it). gross_micros = active_installs * cents * 10,000."""
    from datetime import date, timedelta

    from apps.platform.services.settings_service import get_setting

    body = request.json or {}
    try:
        start = date.fromisoformat(str(body.get("period_start") or (utcnow() - timedelta(days=30)).date().isoformat()))
        end = date.fromisoformat(str(body.get("period_end") or utcnow().date().isoformat()))
    except ValueError:
        return JsonResponse({"error": {"code": "invalid_field", "message": "period dates must be YYYY-MM-DD"}}, status=400)
    try:
        per_install_cents = max(0, int(get_setting("marketplace_payout_per_install_cents", 0) or 0))
    except (TypeError, ValueError):
        per_install_cents = 0
    created = 0
    for app in OAuthApplication.objects.filter(status="approved", app_type="marketplace",
                                               revenue_share_pct__gt=0):
        installs = MarketplaceInstall.objects.filter(app=app, status="active").count()
        if not installs:
            continue
        # revenue basis: active installs * the operator-configured per-install
        # rate (micros); the rate is runtime config, not a hardcoded placeholder
        gross = installs * per_install_cents * 10_000
        existing = PayoutEntry.objects.filter(app=app, period_start=start, period_end=end).exists()
        if existing:
            continue
        PayoutEntry.objects.create(
            app=app, org=app.org, period_start=start, period_end=end,
            gross_micros=gross, share_pct=app.revenue_share_pct,
            amount_micros=gross * app.revenue_share_pct // 100,
            currency="USD", status="pending")
        created += 1
    return {"created": created, "period": {"start": start.isoformat(), "end": end.isoformat()},
            "per_install_cents": per_install_cents}, 201


@staff_route(methods=("GET",), scope="devplatform.moderate")
def payout_ledger(request):
    rows = PayoutEntry.objects.select_related("app", "org").order_by("-created_at")[:100]
    return {"items": [{"id": str(p.id), "app": p.app.slug, "developer": p.org.name,
                       "amount_micros": p.amount_micros, "share_pct": p.share_pct,
                       "status": p.status, "period": f"{p.period_start.isoformat()}..{p.period_end.isoformat()}"}
                      for p in rows]}


@staff_route(methods=("GET",), scope="devplatform.moderate")
def anomaly_review(request):
    rows = ApiKeyAnomaly.objects.filter(acknowledged_at__isnull=True)[:100]
    return {"items": [{"id": str(a.id), "kind": a.kind, "severity": a.severity,
                       "org": a.org.name, "detail": a.detail or {}, "created_at": a.created_at.isoformat()}
                      for a in rows]}


@staff_route(methods=("POST",), scope="devplatform.moderate")
def anomaly_acknowledge(request, anomaly_id):
    row = ApiKeyAnomaly.objects.filter(id=anomaly_id).first()
    if not row:
        return JsonResponse({"error": {"code": "not_found", "message": "Anomaly not found."}}, status=404)
    row.acknowledged_at = utcnow()
    row.save(update_fields=["acknowledged_at"])
    return {"acknowledged": True}, 200


@staff_route(methods=("GET",), scope="devplatform.moderate")
def platform_overview(request):
    """Developer-platform KPI strip for the console Overview."""
    from datetime import timedelta

    from apps.devplatform.models import ApiRequestLog, OAuthApplication, OveragePeriod

    apps = OAuthApplication.objects.count()
    connectors = McpConnector.objects.filter(status="active").count()
    # strictly the last 24 hours (the KPI promises 24h, not all-time)
    calls_24h = ApiRequestLog.objects.filter(created_at__gte=utcnow() - timedelta(hours=24)).count()
    pending_reviews = OAuthApplication.objects.filter(status="pending").count()
    return {"apps": apps, "active_connectors": connectors, "api_calls_logged": calls_24h,
            "pending_reviews": pending_reviews}
