"""Webhook management v2 — dashboard surface (features 5-8).

  * event selection from the configured event registry
  * delivery log viewer with resend + ping
  * dead-letter queue listing (status=dead)
  * live/test mode webhooks
Secrets shown exactly once at creation; HMAC envelope documented in
webhooks_v2.py.
"""
from __future__ import annotations

import secrets

from django.db.models import Q

from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError, paginate
from core.audit import audit

from apps.devplatform import events as evreg
from apps.devplatform.plans import get_plan, resolve_dev_plan_slug
from apps.devplatform.webhooks_v2 import emit_event, resend_delivery
from apps.platform.api import _actor, _check_object_permission, _fernet_encrypt, _no_content, platform_org_route

MANAGE_PERM = "webhooks.manage"


def webhook_dict(w) -> dict:
    return {
        "id": str(w.id),
        "url": w.url,
        "events": list(w.events or []),
        "is_active": w.is_active,
        "mode": getattr(w, "mode", "live") or "live",
        "api_version": getattr(w, "api_version", "") or "",
        "last_delivery_at": w.last_delivery_at.isoformat() if getattr(w, "last_delivery_at", None) else None,
        "created_at": w.created_at.isoformat(),
    }


def delivery_dict(d) -> dict:
    return {
        "id": str(d.id),
        "event_type": d.event_type,
        "status": getattr(d, "status", "") or ("delivered" if d.delivered_at else "failed"),
        "response_status": d.response_status,
        "attempts": d.attempts,
        "next_retry_at": d.next_retry_at.isoformat() if d.next_retry_at else None,
        "delivered_at": d.delivered_at.isoformat() if d.delivered_at else None,
        "last_error": (getattr(d, "last_error", "") or "")[:300],
        "mode": getattr(d, "mode", "live") or "live",
        "created_at": d.created_at.isoformat(),
    }


@platform_org_route(methods=("GET", "POST"), perm=MANAGE_PERM)
def webhooks_collection(request, org_slug=None):
    from apps.platform.models import Webhook

    if request.method == "GET":
        qs = Webhook.objects.filter(org=request.org).order_by("-created_at")
        return paginate(request, qs, webhook_dict)
    return _webhook_create(request)


def _webhook_create(request):
    from apps.platform.models import Webhook

    from apps.devplatform.api_resources import validate_outbound_url
    from apps.devplatform.webhooks_v2 import validate_event_for_plan

    org = request.org
    url = (request.json.get("url") or "").strip()
    try:
        validate_outbound_url(url)
    except ValueError as exc:
        raise ApiError(400, "invalid_url", str(exc), details={"field": "url"}) from None
    plan = get_plan(resolve_dev_plan_slug(org))
    max_endpoints = int(plan.get("max_webhook_endpoints", 1))
    if max_endpoints != -1 and Webhook.objects.filter(org=org, is_active=True).count() >= max_endpoints:
        raise ApiError(403, "entitlement_required",
                       "The configured access profile has reached its webhook endpoint limit.",
                       details={"feature": "max_webhook_endpoints", "limit": max_endpoints})

    events = request.json.get("events")
    if not isinstance(events, list) or not events:
        raise ApiError(400, "invalid_events", "Field 'events' must be a non-empty list.", details={"field": "events"})
    invalid = [e for e in events if not evreg.is_valid_event(str(e))]
    if invalid:
        raise ApiError(400, "invalid_events", f"Unknown events: {', '.join(map(str, invalid))}",
                       details={"known": list(evreg.EVENT_NAMES)})
    ok, reason = validate_event_for_plan(org, events[0])
    if not ok:
        blocked = [e for e in events if not validate_event_for_plan(org, str(e))[0]]
        raise ApiError(403, "entitlement_required",
                       "One or more requested webhook event types are not enabled for this deployment.",
                       details={"feature": "webhook_events", "blocked_events": blocked})

    mode = (request.json.get("mode") or "live").strip().lower()
    if mode not in ("live", "test"):
        raise ApiError(400, "invalid_field", "mode must be 'live' or 'test'.", details={"field": "mode"})

    secret = secrets.token_urlsafe(32)
    hook = Webhook.objects.create(
        org=org,
        url=url,
        secret_enc=_fernet_encrypt(secret),
        secret_hash=sha256_hex(secret),
        events=list(dict.fromkeys(str(e) for e in events)),
        created_by=_actor(request),
        mode=mode,
        api_version="2026-12-01",
    )
    audit("webhook.created", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="webhook", target_id=str(hook.id), metadata={"url": url, "mode": mode}, request=request)
    return {"webhook": webhook_dict(hook), "secret": secret}, 201  # raw secret shown ONCE


def _get_webhook(request, webhook_id):
    from apps.platform.models import Webhook

    hook = Webhook.objects.filter(id=webhook_id).first()
    if not hook:
        raise ApiError(404, "webhook_not_found", "Webhook not found.")
    _check_object_permission(request, hook.org, MANAGE_PERM)
    return hook


@platform_org_route(methods=("PATCH", "DELETE"), perm=MANAGE_PERM)
def webhook_detail(request, org_slug=None, webhook_id=None):
    hook = _get_webhook(request, webhook_id)
    if request.method == "DELETE":
        audit("webhook.deleted", actor_id=request.auth.user_id, org_id=str(hook.org_id),
              target_type="webhook", target_id=str(hook.id), metadata={"url": hook.url}, request=request)
        hook.delete()
        return _no_content()
    body = request.json
    changed = []
    if "url" in body:
        url = (body.get("url") or "").strip()
        from apps.devplatform.api_resources import validate_outbound_url

        try:
            validate_outbound_url(url)
        except ValueError as exc:
            raise ApiError(400, "invalid_url", str(exc), details={"field": "url"}) from None
        hook.url = url
        changed.append("url")
    if "events" in body:
        events = body.get("events")
        if not isinstance(events, list) or not events or any(not evreg.is_valid_event(str(e)) for e in events):
            raise ApiError(400, "invalid_events", "Field 'events' must be a non-empty list of known events.",
                           details={"known": list(evreg.EVENT_NAMES)})
        hook.events = list(dict.fromkeys(str(e) for e in events))
        changed.append("events")
    if "is_active" in body:
        if not isinstance(body.get("is_active"), bool):
            raise ApiError(400, "invalid_field", "Field 'is_active' must be a boolean.", details={"field": "is_active"})
        hook.is_active = body["is_active"]
        changed.append("is_active")
    if not changed:
        raise ApiError(400, "nothing_to_update", "No updatable fields supplied.")
    hook.save()
    audit("webhook.updated", actor_id=request.auth.user_id, org_id=str(hook.org_id),
          target_type="webhook", target_id=str(hook.id), metadata={"fields": changed}, request=request)
    return webhook_dict(hook)


@platform_org_route(methods=("GET",), perm=MANAGE_PERM)
def webhook_deliveries(request, org_slug=None, webhook_id=None):
    """Delivery log viewer (feature 8). Filters: status, event, dead-letter."""
    from apps.platform.models import WebhookDelivery

    hook = _get_webhook(request, webhook_id)
    qs = WebhookDelivery.objects.filter(webhook=hook).order_by("-created_at")
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    event = request.GET.get("event")
    if event:
        qs = qs.filter(event_type=event)
    if request.GET.get("dlq") in ("1", "true"):
        qs = qs.filter(status="dead")
    return paginate(request, qs, delivery_dict)


@platform_org_route(methods=("POST",), perm=MANAGE_PERM)
def webhook_resend(request, org_slug=None, webhook_id=None, delivery_id=None):
    from apps.platform.models import WebhookDelivery

    hook = _get_webhook(request, webhook_id)
    delivery = WebhookDelivery.objects.filter(id=delivery_id, webhook=hook).first()
    if not delivery:
        raise ApiError(404, "not_found", "Delivery not found.")
    result = resend_delivery(delivery)
    if hook.is_active and not hook.last_delivery_at and result["delivered"]:
        hook.last_delivery_at = utcnow()
        hook.save(update_fields=["last_delivery_at"])
    return {"delivery": delivery_dict(delivery), "result": result}


@platform_org_route(methods=("POST",), perm=MANAGE_PERM)
def webhook_ping(request, org_slug=None, webhook_id=None):
    """Send a signed `ping` event to verify receiver configuration.

    The ping is emitted as the dedicated "ping" event type (registered in
    events.py, subscribable like any other event) — never as a fabricated
    booking.created payload. Delivery goes through the signed delivery
    pipeline; the response shape ("ping_sent" + delivery count) is unchanged.
    """
    hook = _get_webhook(request, webhook_id)
    if not hook.is_active:
        raise ApiError(409, "webhook_inactive", "Enable the webhook before sending a ping.")
    count = emit_event(hook.org, "ping",
                       {"webhook_id": str(hook.id), "note": "Configuration test ping"},
                       mode=getattr(hook, "mode", "live") or "live")
    return {"ping_sent": True, "deliveries": count}
