"""Billing REST surface (/api/v1/billing/*).

  GET  /api/v1/billing/plans                — public tier catalog (pricing page)
  GET  /api/v1/billing/subscription         — current org subscription + AI entitlement
  POST /api/v1/billing/subscribe            — start Paystack checkout {tier}
  GET  /api/v1/billing/verify?reference=    — verify + activate a subscription
  POST /api/v1/billing/paystack/webhook     — Paystack webhook (signature-verified)
  GET  /api/v1/billing/ai/usage             — real-time usage dashboard payload
  POST /api/v1/billing/ai/topup             — buy credits {requests_1k}
  GET  /api/v1/billing/ai/topup/verify      — verify + activate a credit pack
  GET  /api/v1/billing/history              — billing events for the org
"""
from __future__ import annotations

import json
import logging

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import utcnow

from core.api import ApiError, api_route

from apps.billing import paystack
from apps.billing.models import AiCreditPack, BillingEvent, Subscription
from apps.billing.tiers import feature_matrix_payload, public_catalog, tier_for
from apps.billing.usage import (get_or_create_subscription, month_usage_calls,
                                resolve_business_org, usage_snapshot)

log = logging.getLogger("aether.billing.api")


def _user(request):
    from apps.accounts.models import User

    u = User.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not u:
        raise ApiError(401, "account_unavailable", "Account is unavailable.")
    return u


def _org_or_402(request):
    org = resolve_business_org(_user(request))
    if org is None:
        raise ApiError(403, "business_account_required",
                       "Billing requires a business account (create or own an organization).")
    return org


# --------------------------------------------------------------------------------------
# plans + subscription state
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="public", rate="60/60")
def plans(request):
    return JsonResponse({"tiers": public_catalog(),
                         "matrix": feature_matrix_payload(),
                         "topup_price_per_1k": float(settings.AI_TOPUP_UNIT_PRICE_PER_1K)})


@api_route(methods=("GET",), auth="user", rate="120/60")
def subscription_state(request):
    user = _user(request)
    org = resolve_business_org(user)
    sub = get_or_create_subscription(org) if org else None
    return JsonResponse({
        "subscription": None if sub is None else {
            "tier": sub.tier, "status": sub.status,
            "current_period_end": sub.current_period_end.isoformat() if sub.current_period_end else None,
            "next_billing_date": sub.next_billing_date.isoformat() if sub.next_billing_date else None,
            "canceled_at": sub.canceled_at.isoformat() if sub.canceled_at else None,
        },
        "usage": usage_snapshot(user, org),
    })


@api_route(methods=("POST",), auth="user", rate="10/300")
def subscribe(request):
    """Start Paystack checkout for a tier. Body: {"tier": "growth"|"dominance"|"enterprise"}."""
    org = _org_or_402(request)
    user = _user(request)
    tier_key = (request.json or {}).get("tier", "")
    cfg = tier_for(tier_key)
    if not cfg or tier_key == "free":
        raise ApiError(400, "invalid_tier", "Choose one of: growth, dominance, enterprise.")
    if not paystack.is_configured():
        raise ApiError(503, "paystack_unconfigured",
                       "Payments are not configured yet. Please contact support.")

    reference = paystack.new_reference("sub")
    amount_kobo = int(round(float(cfg["price_usd_month"]) * 100))
    callback = (getattr(settings, "FRONTEND_URL", "") or "") + "/billing/callback"
    data = paystack.initialize_transaction(
        email=org.owner.email or user.email,
        amount_kobo=amount_kobo,
        reference=reference,
        metadata={"kind": "subscription", "tier": tier_key, "org": org.slug,
                  "user_id": str(user.id)},
        callback_url=callback,
    )
    sub = get_or_create_subscription(org)
    sub.tier = sub.tier if sub.status == "active" else sub.tier  # tier activates on verification
    sub.save(update_fields=["updated_at"])
    BillingEvent.objects.create(event_type="checkout.started", reference=reference,
                                payload={"tier": tier_key, "org": org.slug})
    return JsonResponse({"checkout_url": data.get("authorization_url"),
                         "reference": reference, "tier": tier_key,
                         "amount": cfg["price_usd_month"]})


@api_route(methods=("GET",), auth="user", rate="60/60")
def verify(request):
    """Verify a checkout reference and activate the subscription/top-up."""
    org = _org_or_402(request)
    reference = request.GET.get("reference", "")
    if not reference:
        raise ApiError(400, "missing_reference", "Query parameter 'reference' is required.")
    event = BillingEvent.objects.filter(reference=reference).first()
    if event and event.processed:
        return JsonResponse({"already_processed": True})
    tx = paystack.verify_transaction(reference)
    if tx.get("status") != "success":
        raise ApiError(402, "payment_not_successful", "Payment was not successful. Nothing was activated.")
    metadata = tx.get("metadata") or {}
    kind = metadata.get("kind")
    if kind == "topup":
        _activate_topup(org, reference, tx)
    else:
        _activate_subscription(org, reference, metadata, tx)
    return JsonResponse({"activated": True, "kind": kind or "subscription", "reference": reference})


def _activate_subscription(org, reference: str, metadata: dict, tx: dict) -> Subscription:
    tier = (metadata.get("tier") or "").strip()
    if tier not in settings.SUBSCRIPTION_TIERS or tier == "free":
        log.warning("subscription webhook with unknown tier %s", tier)
        tier = "growth"
    sub = get_or_create_subscription(org)
    sub.tier = tier
    sub.status = "active"
    sub.paystack_customer_code = str((tx.get("customer") or {}).get("customer_code") or "")
    sub.authorization = (tx.get("authorization") or {}) if isinstance(tx.get("authorization"), dict) else {}
    sub.current_period_start = utcnow()
    sub.current_period_end = sub.current_period_start
    from datetime import timedelta

    sub.current_period_end = sub.current_period_start + timedelta(days=30)
    sub.next_billing_date = sub.current_period_end
    sub.canceled_at = None
    sub.save()
    BillingEvent.objects.update_or_create(
        event_type="subscription.activated", reference=reference,
        defaults={"payload": {"tier": tier, "org": org.slug}, "processed": True})
    from core.audit import audit

    audit("billing.subscription_activated", actor_id=str(org.owner_id),
          target_type="org", target_id=str(org.id), metadata={"tier": tier})
    return sub


def _activate_topup(org, reference: str, tx: dict) -> AiCreditPack:
    pack = AiCreditPack.objects.filter(org=org, paystack_reference=reference).first()
    if pack is None:
        # webhook-first arrival: rebuild the pack from the verified transaction
        metadata = tx.get("metadata") or {}
        units = max(1, int(metadata.get("requests_1k") or 1))
        pack = AiCreditPack.objects.create(
            org=org, requests_purchased=units, credits_remaining=0,
            amount_paid=int(tx.get("amount") or 0), paystack_reference=reference)
    pack.status = "active"
    pack.credits_remaining = pack.requests_purchased
    pack.activated_at = utcnow()
    from datetime import timedelta

    _, period_end = None, None
    now = utcnow()
    nxt = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
    pack.expires_at = nxt - timedelta(microseconds=1)  # credits die with the cycle
    pack.save()
    BillingEvent.objects.update_or_create(
        event_type="topup.activated", reference=reference,
        defaults={"payload": {"org": org.slug, "requests_1k": pack.requests_purchased},
                  "processed": True})
    return pack


# --------------------------------------------------------------------------------------
# webhook (signature-verified; idempotent via BillingEvent ledger)
# --------------------------------------------------------------------------------------

@csrf_exempt
def paystack_webhook(request):
    if request.method != "POST":
        return HttpResponse(status=405)
    signature = request.headers.get("x-paystack-signature", "")
    try:
        payload = paystack.parse_webhook(request.body, signature)
    except ApiError as exc:
        return JsonResponse({"error": {"code": exc.code, "message": exc.message}}, status=exc.status)
    event_type = str(payload.get("event") or "unknown")
    data = payload.get("data") or {}
    reference = str(data.get("reference") or "")

    event, created = BillingEvent.objects.get_or_create(
        event_type=event_type, reference=reference, defaults={"payload": payload})
    if not created and event.processed:
        return JsonResponse({"ok": True, "duplicate": True})

    try:
        if event_type == "charge.success":
            metadata = data.get("metadata") or {}
            org_slug = metadata.get("org")
            if org_slug:
                from apps.orgs.models import Organization

                org = Organization.objects.filter(slug=org_slug).first()
                if org:
                    if metadata.get("kind") == "topup":
                        _activate_topup(org, reference, data)
                    elif metadata.get("kind") == "marketplace":
                        from apps.marketplace.api import activate_marketplace_sale

                        activate_marketplace_sale(listing_id=str(metadata.get("listing_id") or ""),
                                                  buyer_org=org, reference=reference)
                    elif metadata.get("kind") == "outcome":
                        # Outcome AI: a tracked-link sale landed → attribute revenue
                        from apps.growth.outcome import record_revenue

                        record_revenue(org, amount_minor=int(data.get("amount") or 0),
                                       ref=reference,
                                       token=str(metadata.get("outcome_token") or ""))
                    else:
                        _activate_subscription(org, reference, metadata, data)
        elif event_type in ("subscription.not_renewed", "subscription.disable"):
            code = str(data.get("subscription_code") or data.get("email_token") or "")
            if code:
                Subscription.objects.filter(paystack_subscription_code=code) \
                    .update(status="canceled", canceled_at=utcnow())
        event.processed = True
        event.save(update_fields=["processed", "updated_at"])
    except Exception as exc:  # noqa: BLE001
        event.processing_error = str(exc)[:500]
        event.save(update_fields=["processing_error", "updated_at"])
        log.exception("paystack webhook processing failed: %s", event_type)
    return JsonResponse({"ok": True})


# --------------------------------------------------------------------------------------
# AI transparency endpoints (web dashboard + mobile Business tab)
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def ai_usage(request):
    """Real-time token consumption + trends + warning level (Directive 6)."""
    user = _user(request)
    org = resolve_business_org(user)
    return JsonResponse({"usage": usage_snapshot(user, org),
                         "calls_this_month": month_usage_calls(org) if org else 0})


@api_route(methods=("POST",), auth="user", rate="20/300")
def ai_topup(request):
    """One-click AI credit purchase. Body: {"requests_1k": >=1}."""
    org = _org_or_402(request)
    user = _user(request)
    units = int((request.json or {}).get("requests_1k") or 0)
    if units < 1 or units > 1000:
        raise ApiError(400, "invalid_amount", "requests_1k must be between 1 and 1000.")
    if not paystack.is_configured():
        raise ApiError(503, "paystack_unconfigured",
                       "Payments are not configured yet. Please contact support.")
    unit_price = float(settings.AI_TOPUP_UNIT_PRICE_PER_1K)
    amount_kobo = int(round(units * unit_price * 100))
    reference = paystack.new_reference("topup")
    pack = AiCreditPack.objects.create(org=org, user=user, requests_purchased=units,
                                       amount_paid=amount_kobo, paystack_reference=reference)
    data = paystack.initialize_transaction(
        email=org.owner.email or user.email,
        amount_kobo=amount_kobo, reference=reference,
        metadata={"kind": "topup", "requests_1k": units, "org": org.slug,
                  "user_id": str(user.id)},
        callback_url=(getattr(settings, "FRONTEND_URL", "") or "") + "/billing/callback",
    )
    return JsonResponse({"checkout_url": data.get("authorization_url"), "reference": reference,
                         "requests_1k": units,
                         "amount_usd": round(units * unit_price, 2)})


@api_route(methods=("GET",), auth="user", rate="60/60")
def ai_topup_verify(request):
    org = _org_or_402(request)
    reference = request.GET.get("reference", "")
    pack = AiCreditPack.objects.filter(org=org, paystack_reference=reference).first()
    if not pack:
        raise ApiError(404, "topup_not_found", "Top-up not found for this reference.")
    if pack.status == "pending":
        tx = paystack.verify_transaction(reference)
        if tx.get("status") == "success":
            _activate_topup(org, reference, tx)
            pack.refresh_from_db()
    from apps.billing.usage import active_credit_balance

    return JsonResponse({"status": pack.status, "credits_remaining": pack.credits_remaining,
                         "expires_at": pack.expires_at.isoformat() if pack.expires_at else None,
                         "org_balance_1k": active_credit_balance(org)})


@api_route(methods=("GET",), auth="user", rate="60/60")
def history(request):
    org = _org_or_402(request)
    # payload.org is a JSON column — scan the recent window and filter in Python
    recent = BillingEvent.objects.all()[:200]
    items = [e for e in recent if (e.payload or {}).get("org") == org.slug][:100]
    return JsonResponse({"items": [{
        "event_type": e.event_type, "reference": e.reference,
        "processed": e.processed, "created_at": e.created_at.isoformat(),
        "amount": (e.payload or {}).get("amount"),
    } for e in items]})
