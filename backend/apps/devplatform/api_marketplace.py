"""Marketplace + developer profiles (features 81-90).

Lifecycle: app registers as an OAuth client (api_marketplace.submit) ->
operator review (control surface approve/reject) -> one-click install through
the OAuth consent screen -> uninstall + data-deletion webhook (84) ->
analytics + revenue payouts (87). The public directory (90) lists approved
apps and MCP connectors.
"""
from __future__ import annotations

import secrets

from django.db.models import Count, Q, Sum
from django.utils.dateparse import parse_date

from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError, paginate
from core.audit import audit

from apps.devplatform.models import (
    AppUsageDaily,
    ConsentRecord,
    DeveloperProfile,
    MarketplaceInstall,
    McpConnector,
    OAuthApplication,
    PayoutEntry,
)
from apps.devplatform.plans import get_plan, resolve_dev_plan_slug
from apps.devplatform.webhooks_v2 import emit_event
from apps.platform.api import _actor, _check_object_permission, _fernet_encrypt, _no_content, platform_org_route


def app_dict(a) -> dict:
    return {
        "id": str(a.id),
        "object": "app",
        "slug": a.slug,
        "name": a.name,
        "description": a.description,
        "tagline": a.tagline,
        "homepage_url": a.homepage_url,
        "logo_url": a.logo_url,
        "category": a.category,
        "app_type": a.app_type,
        "status": a.status,
        "scopes": list(a.scopes or []),
        "is_verified": a.is_verified,
        "install_count": a.install_count,
        "embed_url": a.embed_url,
        "data_deletion_url": a.data_deletion_url,
        "published_at": a.published_at.isoformat() if a.published_at else None,
        "created_at": a.created_at.isoformat(),
    }


def install_dict(i) -> dict:
    return {
        "id": str(i.id),
        "object": "install",
        "app": {"id": str(i.app_id), "slug": i.app.slug, "name": i.app.name},
        "org_id": str(i.org_id),
        "scopes": list(i.scopes or []),
        "status": i.status,
        "installed_at": i.created_at.isoformat(),
        "uninstalled_at": i.uninstalled_at.isoformat() if i.uninstalled_at else None,
        "data_deleted_at": i.data_deleted_at.isoformat() if i.data_deleted_at else None,
    }


def _unique_app_slug(name: str) -> str:
    from django.template.defaultfilters import slugify

    base = slugify(name)[:80] or "app"
    slug = base
    n = 0
    while OAuthApplication.objects.filter(slug=slug).exists():
        n += 1
        slug = f"{base}-{n}"
    return slug


@platform_org_route(methods=("GET", "POST"), perm="api_keys.manage")
def apps_collection(request, org_slug=None):
    if request.method == "GET":
        qs = OAuthApplication.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, app_dict)
    return _app_create(request)


def _app_create(request):
    org = request.org
    body = request.json
    name = (body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "missing_field", "name is required.", details={"field": "name"})
    plan = get_plan(resolve_dev_plan_slug(org))
    if not plan.get("marketplace_publish"):
        raise ApiError(403, "entitlement_required",
                       "Marketplace publishing is not enabled for this deployment.",
                       details={"feature": "marketplace_publish"})
    requested_scopes = [s for s in (body.get("scopes") or []) if s in _oauth_scopes()]
    if not requested_scopes:
        requested_scopes = ["read:bookings", "read:event_types"]
    client_id = f"aethapp_{secrets.token_hex(6)}"
    secret = f"{secrets.token_urlsafe(24)}"
    app = OAuthApplication.objects.create(
        org=org, developer=_actor(request), name=name, slug=_unique_app_slug(name),
        description=(body.get("description") or "")[:2000], tagline=(body.get("tagline") or "")[:160],
        homepage_url=(body.get("homepage_url") or "")[:300], logo_url=(body.get("logo_url") or "")[:400],
        client_id=client_id, client_secret_hash=hash_token(secret), client_secret_enc=_fernet_encrypt(secret),
        is_confidential=bool(body.get("is_confidential", True)),
        redirect_uris=list(body.get("redirect_uris") or [])[:10],
        scopes=requested_scopes, app_type="marketplace",
        category=(body.get("category") or "")[:40],
        data_deletion_url=(body.get("data_deletion_url") or "")[:400],
        revenue_share_pct=int(plan.get("revenue_share_pct") or 0),
    )
    audit("app.registered", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="oauth_app", target_id=str(app.id), metadata={"slug": app.slug}, request=request)
    payload = app_dict(app)
    payload["client_secret"] = secret  # shown exactly once
    return payload, 201


def _oauth_scopes() -> list[str]:
    from apps.devplatform.api_oauth import OAUTH_ALLOWED_SCOPES

    return list(OAUTH_ALLOWED_SCOPES)


@platform_org_route(methods=("PATCH", "DELETE", "POST"), perm="api_keys.manage")
def app_detail(request, org_slug=None, app_id=None):
    app = OAuthApplication.objects.filter(id=app_id).first()
    if not app:
        raise ApiError(404, "not_found", "App not found.")
    _check_object_permission(request, app.org, "api_keys.manage")

    if request.method == "DELETE":
        app.status = "suspended"
        app.save(update_fields=["status"])
        return _no_content()

    if request.method == "POST":
        action = (request.json.get("action") or "").strip()
        if action == "rotate_secret":
            secret = f"{secrets.token_urlsafe(24)}"
            app.client_secret_hash = hash_token(secret)
            app.client_secret_enc = _fernet_encrypt(secret)
            app.save(update_fields=["client_secret_hash", "client_secret_enc"])
            return {"client_id": app.client_id, "client_secret": secret}, 201  # shown once
        if action == "submit_review":
            if not (app.redirect_uris or []):
                raise ApiError(400, "invalid_field", "redirect_uris required before review.",
                               details={"field": "redirect_uris"})
            app.status = "pending"
            app.save(update_fields=["status"])
            audit("app.submitted", actor_id=request.auth.user_id, org_id=str(app.org_id),
                  target_type="oauth_app", target_id=str(app.id), metadata={"slug": app.slug}, request=request)
            return app_dict(app), 200
        raise ApiError(400, "invalid_field", "action must be rotate_secret or submit_review.")

    body = request.json
    for f in ("description", "tagline", "homepage_url", "logo_url", "category", "embed_url", "data_deletion_url"):
        if f in body:
            setattr(app, f, str(body.get(f) or "")[:400])
    if "redirect_uris" in body and isinstance(body.get("redirect_uris"), list):
        app.redirect_uris = [str(u) for u in body["redirect_uris"]][:10]
    app.save()
    return app_dict(app), 200


@platform_org_route(methods=("GET",), perm="api_keys.manage")
def app_installs(request, org_slug=None, app_id=None):
    app = OAuthApplication.objects.filter(id=app_id).first()
    if not app:
        raise ApiError(404, "not_found", "App not found.")
    _check_object_permission(request, app.org, "api_keys.manage")
    qs = MarketplaceInstall.objects.filter(app=app).order_by("-created_at")
    return paginate(request, qs, install_dict)


@platform_org_route(methods=("POST",), perm="org_admin")
def app_uninstall(request, org_slug=None, install_id=None):
    """Uninstall + data-deletion compliance flow (feature 84)."""
    install = MarketplaceInstall.objects.select_related("app", "org").filter(id=install_id).first()
    if not install:
        raise ApiError(404, "not_found", "Install not found.")
    _check_object_permission(request, install.org, "org_admin")
    install.status = "uninstalled"
    install.uninstalled_at = utcnow()
    install.save(update_fields=["status", "uninstalled_at"])
    app = install.app
    OAuthApplication.objects.filter(id=app.id).update(install_count=max(0, app.install_count - 1))
    emit_event(install.org, "app.uninstalled", {"app_slug": app.slug, "org_slug": install.org.slug})
    emit_event(install.org, "app.data_deleted", {
        "app_slug": app.slug, "org_slug": install.org.slug, "requested_by": "org_admin"})
    audit("app.uninstalled", actor_id=request.auth.user_id, org_id=str(install.org_id),
          target_type="install", target_id=str(install.id), metadata={"app": app.slug}, request=request)
    return {"uninstalled": True, "data_deletion_emitted": True, "app": app.slug}, 200


@platform_org_route(methods=("GET",), perm="api_keys.manage")
def app_analytics(request, org_slug=None, app_id=None):
    """Installs / active orgs / API calls per app (feature 86)."""
    from django.db.models import Sum

    from apps.devplatform.models import ApiRequestLog

    app = OAuthApplication.objects.filter(id=app_id).first()
    if not app:
        raise ApiError(404, "not_found", "App not found.")
    _check_object_permission(request, app.org, "api_keys.manage")
    days = 30
    from datetime import timedelta

    since = utcnow() - timedelta(days=days)
    daily = list(AppUsageDaily.objects.filter(app=app, day__gte=since.date()).order_by("day"))
    calls = ApiRequestLog.objects.filter(oauth_app=app, created_at__gte=since).count()
    active = ApiRequestLog.objects.filter(oauth_app=app, created_at__gte=since).values("org").distinct().count()
    installs = MarketplaceInstall.objects.filter(app=app).count()
    return {
        "app": {"id": str(app.id), "slug": app.slug, "name": app.name},
        "window_days": days,
        "installs": installs,
        "active_orgs": active,
        "api_calls": calls,
        "daily": [{"day": d.day.isoformat(), "api_calls": d.api_calls, "installs": d.installs,
                   "uninstalls": d.uninstalls, "active_orgs": d.active_orgs} for d in daily],
    }, 200


@platform_org_route(methods=("GET",), perm="api_keys.manage")
def payouts_list(request, org_slug=None):
    qs = PayoutEntry.objects.filter(org=request.org).order_by("-created_at")
    return paginate(request, qs, _payout_dict)


def _payout_dict(p) -> dict:
    return {
        "id": str(p.id), "object": "payout", "app": {"id": str(p.app_id), "slug": p.app.slug},
        "period_start": p.period_start.isoformat(), "period_end": p.period_end.isoformat(),
        "gross_micros": p.gross_micros, "share_pct": p.share_pct, "amount_micros": p.amount_micros,
        "currency": p.currency, "status": p.status,
        "paid_at": p.paid_at.isoformat() if p.paid_at else None,
    }


@platform_org_route(methods=("GET", "PUT"), perm="org_admin")
def developer_profile_view(request, org_slug=None):
    profile, _ = DeveloperProfile.objects.get_or_create(org=request.org, defaults={"display_name": request.org.name})
    if request.method == "GET":
        return _profile_dict(profile), 200
    body = request.json
    if "display_name" in body:
        profile.display_name = str(body["display_name"])[:160]
    if "bio" in body:
        profile.bio = str(body["bio"])[:2000]
    if "website" in body:
        profile.website = str(body["website"])[:300]
    if not profile.onboarded_at:
        profile.onboarded_at = utcnow()
    profile.save()
    return _profile_dict(profile), 200


def _profile_dict(p) -> dict:
    return {
        "id": str(p.id), "object": "developer_profile", "display_name": p.display_name,
        "bio": p.bio, "website": p.website, "verified": p.verified, "badge": p.badge,
        "onboarded_at": p.onboarded_at.isoformat() if p.onboarded_at else None,
        "org": {"id": str(p.org_id), "slug": p.org.slug, "name": p.org.name},
    }


# ----------------------------------------------------------------------------------
# public directory (90)
# ----------------------------------------------------------------------------------

def directory(request):
    """GET /api/v1/dev/directory — approved apps + public MCP connectors."""
    apps = OAuthApplication.objects.filter(status="approved", app_type__in=("marketplace", "agent"))[:100]
    connectors = McpConnector.objects.filter(status="active", is_public_directory=True)[:100]
    return {
        "apps": [
            {"slug": a.slug, "name": a.name, "tagline": a.tagline, "category": a.category,
             "logo_url": a.logo_url, "verified": a.is_verified, "install_count": a.install_count,
             "developer": a.org.name}
            for a in apps
        ],
        "agents": [
            {"slug": c.slug, "name": c.name, "vendor": c.vendor, "agent_kind": c.agent_kind,
             "bookings_created": c.bookings_created, "org": c.org.name}
            for c in connectors
        ],
    }


def consent_screen_data(request):
    """GET /api/v1/dev/oauth/consent-preview?client_id= — what the consent screen will show."""
    client_id = request.GET.get("client_id") or ""
    app = OAuthApplication.objects.filter(client_id=client_id, status="approved").first()
    if not app:
        raise ApiError(404, "not_found", "Unknown client_id.")
    return {
        "client_id": client_id,
        "app_name": app.name,
        "app_slug": app.slug,
        "developer": app.org.name,
        "verified": app.is_verified,
        "scopes": list(app.scopes or []),
        "redirect_uris": list(app.redirect_uris or []),
    }
