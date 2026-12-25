"""Marketplace REST surface (/api/v1/marketplace/*).

  GET  /api/v1/marketplace/catalog            — public catalog (published only)
  GET  /api/v1/marketplace/catalog/<slug>     — public listing detail
  POST /api/v1/marketplace/seller/register    — become a seller (Google-auth user)
  POST /api/v1/marketplace/seller/verify-domain — issue token / verify domain
  POST /api/v1/marketplace/seller/payout      — attach Paystack payout recipient
  GET  /api/v1/marketplace/seller/listings    — seller's own listings
  POST /api/v1/marketplace/seller/listings    — submit listing + version (triggers scan)
  POST /api/v1/marketplace/buy/<slug>         — checkout a listing (Paystack)
  GET  /api/v1/marketplace/governance/*       — ADMIN ONLY governance queue
"""
from __future__ import annotations

import json

from django.conf import settings
from django.http import JsonResponse

from core.api import ApiError, api_route

from apps.billing import paystack
from apps.marketplace import services
from apps.marketplace.models import (CommissionLedger, ConnectorListing,
                                     ConnectorVersion, SandboxRun,
                                     SecurityScan, SellerProfile)


def _user(request):
    from apps.accounts.models import User

    u = User.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not u:
        raise ApiError(401, "account_unavailable", "Account is unavailable.")
    return u


def _seller(request) -> SellerProfile:
    seller = SellerProfile.objects.filter(user=_user(request)).first()
    if not seller:
        raise ApiError(403, "not_a_seller",
                       "Register as a marketplace seller first (Google-verified identity required).")
    if seller.is_suspended:
        raise ApiError(403, "seller_suspended", "This seller account is suspended.")
    return seller


def _listing_dict(l: ConnectorListing, *, detail: bool = False) -> dict:
    base = {
        "id": str(l.id), "name": l.name, "slug": l.slug, "category": l.category,
        "tagline": l.tagline, "price_cents": l.price_cents,
        "is_subscription": l.is_subscription, "install_count": l.install_count,
        "avg_rating": float(l.avg_rating), "seller": l.seller.display_name or "",
        "status": l.status,
    }
    if detail:
        base["description"] = l.description
        base["versions"] = [{
            "version": v.version, "changelog": v.changelog[:400],
            "created_at": v.created_at.isoformat(),
        } for v in l.versions.filter(is_active=True)[:10]]
    return base


# --------------------------------------------------------------------------------------
# public catalog
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="public", rate="120/60")
def catalog(request):
    qs = ConnectorListing.objects.filter(status="published")
    category = request.GET.get("category")
    if category:
        qs = qs.filter(category=category)
    q = (request.GET.get("q") or "").strip()
    if q:
        from django.db.models import Q

        qs = qs.filter(Q(name__icontains=q) | Q(tagline__icontains=q) | Q(description__icontains=q))
    items = [_listing_dict(l) for l in qs[:60]]
    return JsonResponse({"items": items, "total": len(items)})


@api_route(methods=("GET",), auth="public", rate="120/60")
def catalog_detail(request, slug):
    l = ConnectorListing.objects.filter(slug=slug, status="published").first()
    if not l:
        raise ApiError(404, "not_found", "Connector not found.")
    return JsonResponse(_listing_dict(l, detail=True))


# --------------------------------------------------------------------------------------
# seller onboarding (Google-auth verified identity; Directive 3)
# --------------------------------------------------------------------------------------

@api_route(methods=("POST",), auth="user", rate="10/60")
def seller_register(request):
    user = _user(request)
    body = request.json or {}
    if SellerProfile.objects.filter(user=user).exists():
        raise ApiError(409, "already_registered", "You are already a marketplace seller.")
    # Google-auth identity required for ALL marketplace participants
    has_google = user.socialaccount_set.filter(provider="google").exists()
    if not has_google:
        raise ApiError(403, "google_auth_required",
                       "Marketplace participation requires a Google-authenticated account. "
                       "Sign in with Google first.")
    seller = SellerProfile.objects.create(
        user=user, display_name=(body.get("display_name") or user.display_name or user.email)[:120],
        domain=(body.get("domain") or "").strip().lower()[:253])
    token = services.issue_domain_token(seller)
    return JsonResponse({"seller_id": str(seller.id), "domain_verification": seller.domain_verification,
                         "verification_token": token,
                         "instructions": "Publish the token as a TXT record on your domain apex, "
                                         "or verify via Google Workspace, then call verify-domain."})


@api_route(methods=("POST",), auth="user", rate="10/60")
def seller_verify_domain(request):
    seller = _seller(request)
    if (request.json or {}).get("domain"):
        seller.domain = str(request.json["domain"]).strip().lower()[:253]
        seller.save(update_fields=["domain", "updated_at"])
        services.issue_domain_token(seller)
    ok = services.verify_domain(seller)
    return JsonResponse({"verified": ok, "domain_verification": seller.domain_verification,
                         "verification_token": seller.verification_token})


@api_route(methods=("POST",), auth="user", rate="10/60")
def seller_payout(request):
    seller = _seller(request)
    body = request.json or {}
    code = services.set_payout_recipient(
        seller, name=str(body.get("name") or seller.display_name),
        account_number=str(body.get("account_number") or ""),
        bank_code=str(body.get("bank_code") or ""))
    return JsonResponse({"recipient_attached": bool(code)})


@api_route(methods=("GET",), auth="user", rate="60/60")
def seller_listings(request):
    seller = _seller(request)
    items = [_listing_dict(l) for l in seller.listings.all()[:100]]
    sales = [{
        "listing": s.listing.name, "gross_cents": s.gross_cents,
        "commission_cents": s.commission_cents, "net_cents": s.net_cents,
        "state": s.state, "escrow_release_at": s.escrow_release_at.isoformat(),
        "created_at": s.created_at.isoformat(),
    } for s in seller.sales.all()[:100]]
    return JsonResponse({"items": items, "sales": sales})


@api_route(methods=("POST",), auth="user", rate="10/60")
def seller_submit_listing(request):
    """Create/update a listing + submit a version for scan & sandbox run."""
    seller = _seller(request)
    body = request.json or {}
    slug = (body.get("slug") or "").strip()
    if not slug:
        raise ApiError(400, "invalid_body", "slug is required.")
    listing = ConnectorListing.objects.filter(slug=slug, seller=seller).first()
    if listing is None:
        import re as _re

        if not _re.fullmatch(r"[a-z0-9][a-z0-9-]{1,138}", slug):
            raise ApiError(400, "invalid_slug", "Slug must be lowercase kebab-case.")
        listing = ConnectorListing.objects.create(
            seller=seller, name=str(body.get("name") or slug)[:140], slug=slug)
    for field in ("name", "tagline", "description", "category", "icon"):
        if body.get(field) is not None:
            setattr(listing, field, str(body[field])[:200 if field in ("name", "tagline", "icon") else 16 if field == "category" else 100000])
    if body.get("price_cents") is not None:
        listing.price_cents = max(0, int(body["price_cents"]))
    listing.is_subscription = bool(body.get("is_subscription"))
    listing.docker_image = str(body.get("docker_image") or listing.docker_image)[:255]
    listing.status = "scanning"
    listing.rejection_reason = ""
    listing.save()

    version = ConnectorVersion.objects.create(
        listing=listing, version=str(body.get("version") or "1.0.0")[:24],
        manifest=body.get("manifest") or {}, changelog=str(body.get("changelog") or "")[:4000])
    version.source_bundle = services.source_bundle_path(version)
    version.save(update_fields=["source_bundle", "updated_at"])
    scan = services.run_security_scan(version, source_text=str(body.get("source") or ""))
    run = services.run_sandbox(version)
    if scan.verdict == "clean" and run.outcome == "ok":
        listing.status = "pending"  # operator approval queue
        version.is_active = True
        version.save(update_fields=["is_active", "updated_at"])
    elif scan.verdict == "blocked":
        listing.status = "rejected"
        listing.rejection_reason = "Security scan: " + "; ".join(
            f.get("rule", "") for f in scan.automated_findings[:3]) or "AI review blocked"
    else:
        listing.status = "pending"
        listing.rejection_reason = ""
    listing.save(update_fields=["status", "rejection_reason", "updated_at"])
    return JsonResponse({
        "listing": _listing_dict(listing), "scan": {"verdict": scan.verdict,
                                                    "findings": scan.automated_findings[:10]},
        "sandbox": {"outcome": run.outcome, "duration_ms": run.duration_ms}})


@api_route(methods=("POST",), auth="user", rate="10/60")
def buy(request, slug):
    """Checkout a published connector — Paystack hosted checkout; commission
    + escrow recorded on webhook verification."""
    l = ConnectorListing.objects.filter(slug=slug, status="published").first()
    if not l:
        raise ApiError(404, "not_found", "Connector not found.")
    user = _user(request)
    if l.seller.user_id == user.id:
        raise ApiError(400, "own_listing", "You cannot buy your own connector.")
    if not paystack.is_configured():
        raise ApiError(503, "paystack_unconfigured", "Payments are not configured yet.")
    reference = paystack.new_reference("mkt")
    from apps.orgs.models import Organization

    org = Organization.objects.filter(owner=user).first()
    data = paystack.initialize_transaction(
        email=user.email, amount_kobo=int(l.price_cents), reference=reference,
        metadata={"kind": "marketplace", "listing": l.slug, "listing_id": str(l.id),
                  "user_id": str(user.id), "org": org.slug if org else ""},
        callback_url=(getattr(settings, "FRONTEND_URL", "") or "") + "/marketplace/callback")
    return JsonResponse({"checkout_url": data.get("authorization_url"),
                         "reference": reference, "amount": l.price_cents / 100})


def activate_marketplace_sale(*, listing_id: str, buyer_org=None, reference: str) -> CommissionLedger | None:
    """Called by the Paystack webhook on charge.success (kind=marketplace)."""
    l = ConnectorListing.objects.filter(id=listing_id).first()
    if not l:
        return None
    sale = services.record_sale(listing=l, buyer_org=buyer_org, paystack_reference=reference)
    l.install_count += 1
    l.save(update_fields=["install_count", "updated_at"])
    return sale


# --------------------------------------------------------------------------------------
# ADMIN governance (Directive 3: admin shows ONLY marketplace governance)
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def governance_queue(request):
    status = request.GET.get("status", "pending")
    qs = ConnectorListing.objects.filter(status=status)[:100]
    return JsonResponse({"items": [{
        **_listing_dict(l),
        "latest_scan": (lambda s: {"verdict": s.verdict, "findings": len(s.automated_findings),
                                   "ai_reasons": (s.ai_review or {}).get("reasons", [])})(
            l.versions.first().scans.first()) if l.versions.exists() and
            l.versions.first().scans.exists() else None,
        "rejection_reason": l.rejection_reason,
    } for l in qs], "total": qs.count()})


@api_route(methods=("POST",), auth="user", staff=True, rate="30/60")
def governance_decide(request, listing_id):
    l = ConnectorListing.objects.filter(id=listing_id).first()
    if not l:
        raise ApiError(404, "not_found", "Listing not found.")
    body = request.json or {}
    decision = str(body.get("decision") or "")
    if decision not in ("approve", "publish", "reject", "suspend"):
        raise ApiError(400, "invalid_decision", "decision: approve | publish | reject | suspend")
    if decision == "approve":
        l.status = "approved"
    elif decision == "publish":
        l.status = "published"
    elif decision == "reject":
        l.status = "rejected"
        l.rejection_reason = str(body.get("reason") or "Policy violation")[:1000]
    else:
        l.status = "suspended"
    l.save(update_fields=["status", "rejection_reason", "updated_at"])
    return JsonResponse({"id": str(l.id), "status": l.status})


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def governance_container_health(request):
    """Container health + resource usage across recent sandbox runs."""
    runs = SandboxRun.objects.select_related("version", "version__listing")[:100]
    return JsonResponse({"items": [{
        "listing": r.version.listing.slug, "version": r.version.version,
        "outcome": r.outcome, "duration_ms": r.duration_ms,
        "cpu_seconds": float(r.cpu_seconds), "memory_peak_mb": r.memory_peak_mb,
        "network_policy": r.network_policy, "created_at": r.created_at.isoformat(),
    } for r in runs]})


@api_route(methods=("GET",), auth="user", staff=True, rate="60/60")
def governance_revenue(request):
    from django.db.models import Sum

    agg = CommissionLedger.objects.aggregate(
        gross=Sum("gross_cents"), commission=Sum("commission_cents"))
    escrow = CommissionLedger.objects.filter(state__in=("recorded", "escrowed")) \
        .aggregate(held=Sum("net_cents"))
    rows = CommissionLedger.objects.select_related("listing", "seller")[:100]
    return JsonResponse({
        "totals": {"gross_cents": int(agg["gross"] or 0),
                   "commission_cents": int(agg["commission"] or 0),
                   "escrow_held_net_cents": int(escrow["held"] or 0)},
        "recent": [{
            "listing": r.listing.slug, "seller": r.seller.display_name,
            "gross_cents": r.gross_cents, "commission_cents": r.commission_cents,
            "net_cents": r.net_cents, "state": r.state,
            "escrow_release_at": r.escrow_release_at.isoformat(),
        } for r in rows]})
