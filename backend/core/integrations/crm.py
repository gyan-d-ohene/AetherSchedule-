"""CRM, team alerts and automation connectors.

* hubspot_upsert_contact / hubspot_log_meeting  — contacts + engagement records;
* salesforce_upsert_lead                        — leads via Salesforce REST;
* slack_post_booking_card                       — instant booking/cancel cards;
* emit_webhook_event                            — signed outbound events
  (booking.created / booking.rescheduled / booking.canceled / waitlist.promoted /
  payment.succeeded) consumed by Zapier, Make and n8n. Deliveries land in
  webhook_deliveries with HMAC-SHA256 signing headers
  (X-Aether-Signature: sha256=<hex>) and exponential retries via Celery.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import timedelta

import httpx

from aether_shared.utils import sha256_hex, utcnow

from core.crypto import decrypt_secret
from core.integrations.providers import http_post


# ---------------------------------------------------------------------------
# HubSpot
# ---------------------------------------------------------------------------


def hubspot_upsert_contact(account, booking) -> dict | None:
    """Create or update the attendee contact by email; returns the contact id."""
    token = decrypt_secret(account.access_token_enc)
    if not token:
        return None
    body = {
        "properties": {
            "email": booking.attendee_email,
            "firstname": (booking.attendee_name or "").split(" ")[0] or "",
            "lastname": " ".join((booking.attendee_name or "").split(" ")[1:]),
            "phone": booking.attendee_phone or "",
        }
    }
    data = http_post("hubspot", "https://api.hubapi.com/crm/v3/objects/contacts",
                     token=token, json_body=body)
    return data.get("id")


def hubspot_log_meeting(account, booking, outcome: str) -> dict | None:
    token = decrypt_secret(account.access_token_enc)
    if not token:
        return None
    contact_id = hubspot_upsert_contact(account, booking)
    if not contact_id:
        return None
    engagement = {
        "engagement": {
            "active": True, "type": "MEETING",
            "timestamp": int(booking.starts_at.timestamp() * 1000),
        },
        "associations": {"contactIds": [int(contact_id)] if str(contact_id).isdigit() else []},
        "metadata": {
            "title": f"{booking.event_type.name} — {outcome}",
            "body": f"AetherSchedule booking {booking.id}",
            "startTime": int(booking.starts_at.timestamp() * 1000),
            "endTime": int(booking.ends_at.timestamp() * 1000),
        },
    }
    return http_post("hubspot", "https://api.hubapi.com/engagements/v1/engagements",
                     token=token, json_body=engagement)


# ---------------------------------------------------------------------------
# Salesforce
# ---------------------------------------------------------------------------


def salesforce_upsert_lead(account, booking) -> dict | None:
    """Create/update a Lead for the booking contact (org-agnostic external id)."""
    token = decrypt_secret(account.access_token_enc)
    instance_url = account.provider_account_id  # store instance URL here for SF
    if not token or not instance_url:
        return None
    body = {
        "Email": booking.attendee_email,
        "LastName": (booking.attendee_name or booking.attendee_email.split("@")[0] or "Unknown")[:80],
        "Company": (booking.answers or {}).get("company") or "Unknown",
        "Phone": booking.attendee_phone or "",
        "Description": f"AetherSchedule booking {booking.id}",
    }
    data = http_post(
        "salesforce",
        f"{instance_url}/services/data/v60.0/sobjects/Lead/{booking.attendee_email}?_upsertColumn=Email",
        token=token, json_body=body,
    )
    return data


# ---------------------------------------------------------------------------
# Slack
# ---------------------------------------------------------------------------


def slack_post_card(account, text: str, blocks: list | None = None) -> dict | None:
    """Post a booking card to the workspace's configured channel."""
    token = decrypt_secret(account.access_token_enc)
    if not token:
        return None
    channel = account.provider_account_id or os_channel_default()
    body: dict = {"channel": channel, "text": text}
    if blocks:
        body["blocks"] = blocks
    return http_post("slack", "https://slack.com/api/chat.postMessage", token=token, json_body=body)


def os_channel_default() -> str:
    import os as _os

    return _os.environ.get("SLACK_DEFAULT_CHANNEL", "#bookings")


def booking_card_text(action: str, booking, et_name: str, when_local: str) -> str:
    emoji = {"created": ":white_check_mark:", "rescheduled": ":arrows_counterclockwise:",
             "cancelled": ":x:", "no_show": ":ghost:", "payment": ":moneybag:"}.get(action, ":calendar:")
    return (
        f"{emoji} *{et_name}* — {action.replace('_', ' ')}\n"
        f"*Attendee:* {booking.attendee_name} ({booking.attendee_email})\n"
        f"*When:* {when_local}"
    )


# ---------------------------------------------------------------------------
# outbound signed webhooks (Zapier / Make / n8n)
# ---------------------------------------------------------------------------

MAX_ATTEMPTS = 8
RETRY_BACKOFF_SECONDS = [30, 120, 600, 1800, 7200, 21600, 86400]


def sign_payload(secret: str, timestamp: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()


def dispatch_webhook_event(event_type: str, payload: dict) -> int:
    """Queue delivery rows for every active webhook subscribed to event_type."""
    from apps.platform.models import Webhook, WebhookDelivery

    count = 0
    for hook in Webhook.objects.filter(is_active=True):
        events = hook.events or []
        if "*" not in events and event_type not in events:
            continue
        WebhookDelivery.objects.create(
            webhook=hook, event_type=event_type,
            payload={"event": event_type, "data": payload, "sent_at": utcnow().isoformat()},
        )
        count += 1
    return count


def attempt_delivery(delivery) -> dict:
    """One delivery attempt with HMAC signing. Called by the Celery retry loop."""
    from apps.platform.models import WebhookDelivery

    hook = delivery.webhook
    secret = decrypt_secret(hook.secret_enc) or ""
    raw = json.dumps(delivery.payload, separators=(",", ":"), sort_keys=True).encode()
    timestamp = str(int(utcnow().timestamp()))
    signature = sign_payload(secret, timestamp, raw)
    headers = {
        "Content-Type": "application/json",
        "X-Aether-Event": delivery.event_type,
        "X-Aether-Timestamp": timestamp,
        "X-Aether-Signature": f"sha256={signature}",
    }
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(hook.url, content=raw, headers=headers)
    ok = resp.status_code < 400
    delivery.attempts += 1
    delivery.response_status = resp.status_code
    delivery.response_body = resp.text[:2000]
    if ok:
        delivery.delivered_at = utcnow()
        delivery.next_retry_at = None
    else:
        idx = min(delivery.attempts - 1, len(RETRY_BACKOFF_SECONDS) - 1)
        delivery.next_retry_at = utcnow() + timedelta(seconds=RETRY_BACKOFF_SECONDS[idx])
    delivery.save()
    return {"ok": ok, "status": resp.status_code}
