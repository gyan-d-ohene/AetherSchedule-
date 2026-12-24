"""Webhook delivery engine v2 (features 5-8, 97).

Differences from the legacy platform pipeline (which keeps running untouched
for existing webhooks):
  * Stripe-style signed envelopes: `X-Aether-Signature: t=<unix>,v1=<hex>`
    where v1 = HMAC-SHA256(secret, f"{t}.{body}") — receivers verify the
    timestamp AND signature, which kills replay attacks (feature 6).
  * Fixed exponential backoff schedule (30s → 1d, 8 attempts) after which the
    delivery lands in the dead-letter state `dead` (feature 7); the dashboard
    and API can re-send from the DLQ (feature 8).
  * Delivery records carry status (pending|delivered|failed|dead) + mode so
    test-mode webhooks only ever receive sandbox events.
  * Every emission flows through emit_event() — the single place where event
    validation, schema versioning and plan gating apply.
"""
from __future__ import annotations

import hashlib
import hmac as hmac_mod
import json as jsonlib

import httpx
from django.utils import timezone as dj_tz

from aether_shared.utils import sha256_hex, utcnow

from apps.devplatform.models import DEFAULT_RETRY_BACKOFF, WebhookEventOutbox
from apps.devplatform.plans import get_plan, resolve_dev_plan_slug


def _fernet_decrypt(value) -> str | None:
    if not value:
        return None
    try:
        from cryptography.fernet import Fernet

        from django.conf import settings as dj_settings

        return Fernet(dj_settings.FERNET_KEY.encode()).decrypt(bytes(value)).decode()
    except Exception:  # noqa: BLE001
        return None


def webhook_signing_key(hook) -> str:
    secret = _fernet_decrypt(getattr(hook, "secret_enc", None))
    return secret or getattr(hook, "secret_hash", "") or ""


def sign_body(secret: str, body: bytes, timestamp: int) -> str:
    return hmac_mod.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()


def build_envelope(event: str, data: dict, delivery_id: str, api_version: str = "2026-12-01") -> bytes:
    return jsonlib.dumps(
        {
            "event": event,
            "api_version": api_version,
            "created_at": utcnow().isoformat(),
            "data": data,
        },
        separators=(",", ":"),
    ).encode()


def validate_event_for_plan(org, event: str) -> tuple[bool, str]:
    """Apply the effective developer entitlement profile to webhook event families."""
    plan = get_plan(resolve_dev_plan_slug(org))
    family = plan.get("webhook_events", "core")
    if family == "all":
        return True, ""
    from apps.devplatform.events import EVENT_CORE

    if event in EVENT_CORE:
        return True, ""
    return False, "event_not_in_plan"


def emit_event(org, event: str, data: dict, *, mode: str = "live", api_version: str = "2026-12-01") -> int:
    """Fan an event out to every subscribed webhook. Returns delivery count.
    Legacy webhooks (no api_version column set) receive the legacy envelope
    through the platform outbox; v2 webhooks get signed delivery here.
    Delivery is asynchronous: each WebhookDelivery row is handed to the
    devplatform.deliver_webhook_v2 Celery task; when CELERY_TASK_ALWAYS_EAGER
    is set the task runs inline so tests and eager dev loops get deterministic
    delivery without a broker. Sandbox (test-mode) emissions are never
    event-policy checked only for live traffic; test traffic is delivered only
    to test-mode hooks."""
    from apps.platform.models import Webhook, WebhookDelivery

    if mode != "test":
        ok, _reason = validate_event_for_plan(org, event)
        if not ok:
            return 0

    hooks = Webhook.objects.filter(org=org, is_active=True)
    count = 0
    for hook in hooks:
        subscribed = hook.events or []
        if subscribed and event not in subscribed:
            continue
        hook_mode = getattr(hook, "mode", "live") or "live"
        if hook_mode != mode:
            # test-mode webhooks receive ONLY sandbox events, live hooks never do
            continue
        if not getattr(hook, "api_version", ""):
            # legacy webhook (created pre-v2): fed by the platform outbox
            # pipeline instead — never double-deliver.
            continue
        delivery = WebhookDelivery.objects.create(
            webhook=hook, event_type=event, payload={"data": data}, attempts=0,
            status="pending", mode=mode, api_version=api_version, data_json=data,
        )
        _dispatch_delivery(delivery.id)
        count += 1

    # outbox row keeps a durable audit trail of emissions (and feeds DLQ replay)
    WebhookEventOutbox.objects.create(org=org, event=event, payload=data, mode=mode, delivered=count > 0)
    return count


def _dispatch_delivery(delivery_id: str) -> None:
    """Hand one delivery row to the Celery task. Inline ONLY when
    CELERY_TASK_ALWAYS_EAGER is set (tests / eager dev loops); production always
    goes through the broker so the request path never blocks on HTTP fan-out."""
    from django.conf import settings as dj_settings

    from apps.devplatform.tasks import deliver_webhook_v2

    if getattr(dj_settings, "CELERY_TASK_ALWAYS_EAGER", False):
        try:
            deliver_webhook_v2(delivery_id)
        except Exception:  # noqa: BLE001 — eager delivery must not break emission
            pass
        return
    try:
        deliver_webhook_v2.delay(delivery_id)
    except Exception:  # noqa: BLE001 — broker hiccup: the row stays pending for the retry sweep
        pass


def attempt_delivery(delivery) -> dict:
    """One HTTP attempt for a delivery row. Updates and returns state:
    {"delivered": bool, "status": "pending"|"delivered"|"failed"|"dead", "next_retry_at": dt|None}.
    The endpoint URL is re-validated before every attempt (SSRF guard): rows
    stored before the write-time check, or edited out-of-band, can never push
    signed payloads at private/loopback/link-local addresses."""
    from apps.devplatform.api_resources import validate_outbound_url
    from apps.platform.models import WebhookDelivery

    hook = delivery.webhook
    try:
        validate_outbound_url(hook.url)
    except ValueError as exc:
        WebhookDelivery.objects.filter(id=delivery.id).update(
            attempts=delivery.attempts + 1, status="dead", next_retry_at=None, last_error=str(exc)[:500],
        )
        return {"delivered": False, "status": "dead", "attempts": delivery.attempts + 1,
                "next_retry_at": None, "error": str(exc)}
    body = build_envelope(
        delivery.event_type, delivery.data_json or delivery.payload.get("data") or delivery.payload,
        str(delivery.id), delivery.api_version or "2026-12-01",
    )
    secret = webhook_signing_key(hook)
    ts = int(utcnow().timestamp())
    signature = sign_body(secret, body, ts)
    attempts = delivery.attempts + 1
    headers = {
        "Content-Type": "application/json",
        "X-Aether-Event": delivery.event_type,
        "X-Aether-Signature": f"t={ts},v1={signature}",
        "X-Aether-Timestamp": str(ts),
        "X-Aether-Delivery": str(delivery.id),
        "X-Aether-Api-Version": delivery.api_version or "2026-12-01",
        "User-Agent": "AetherSchedule-Webhooks/2.0",
    }
    delivered = False
    error = ""
    resp_status = None
    resp_body = ""
    try:
        resp = httpx.post(hook.url, content=body, headers=headers, timeout=10.0,
                          follow_redirects=False)
        resp_status = resp.status_code
        resp_body = resp.text[:2000]
        delivered = 200 <= resp.status_code < 300
        if not delivered:
            error = f"target returned {resp.status_code}"
    except Exception as exc:  # noqa: BLE001
        error = str(exc)[:500]

    delivery.attempts = attempts
    delivery.response_status = resp_status
    delivery.response_body = resp_body
    schedule = DEFAULT_RETRY_BACKOFF
    max_attempts = len(schedule)
    if delivered:
        delivery.delivered_at = utcnow()
        delivery.next_retry_at = None
        delivery.status = "delivered"
    elif attempts >= max_attempts:
        delivery.status = "dead"
        delivery.next_retry_at = None
        delivery.last_error = error
    else:
        delay = schedule[min(attempts - 1, max_attempts - 1)]
        delivery.next_retry_at = utcnow() + dj_tz.timedelta(seconds=delay)
        delivery.status = "failed"
        delivery.last_error = error
    WebhookDelivery.objects.filter(id=delivery.id).update(
        attempts=delivery.attempts, response_status=delivery.response_status,
        response_body=delivery.response_body, delivered_at=delivery.delivered_at,
        next_retry_at=delivery.next_retry_at, status=delivery.status, last_error=delivery.last_error,
    )
    return {"delivered": delivered, "status": delivery.status, "attempts": attempts,
            "next_retry_at": delivery.next_retry_at.isoformat() if delivery.next_retry_at else None,
            "error": error}


def resend_delivery(delivery) -> dict:
    """Manual re-send from the viewer / DLQ (feature 8): resets counters and
    attempts immediately."""
    from apps.platform.models import WebhookDelivery

    delivery.attempts = 0
    delivery.delivered_at = None
    delivery.status = "pending"
    delivery.next_retry_at = None
    WebhookDelivery.objects.filter(id=delivery.id).update(attempts=0, delivered_at=None, status="pending", next_retry_at=None)
    return attempt_delivery(delivery)


def verify_signature_header(secret: str, body: bytes, header_value: str, tolerance_seconds: int = 300) -> bool:
    """Receiver-side helper (documented in the guides): checks freshness + v1 sig."""
    try:
        parts = dict(p.split("=", 1) for p in header_value.split(","))
        ts = int(parts["t"])
        v1 = parts["v1"]
    except Exception:  # noqa: BLE001
        return False
    if abs(utcnow().timestamp() - ts) > tolerance_seconds:
        return False
    expected = sign_body(secret, body, ts)
    return hmac_mod.compare_digest(expected, v1)


def secret_fingerprint(secret: str) -> str:
    return sha256_hex(secret)[:8]
