"""Novu — notification orchestration (novuhq/novu) via the REST API.

When NOVU_API_KEY is configured, key notification events (booking confirmed,
reminder, cancelled, rescheduled, payment succeeded, account security) are
also triggered on Novu so its workflows can fan out email/SMS/push/in-app
channels. Delivery stays honest end to end:

  * with Novu  → the Novu ``trigger`` call is the delivery (provider-side
    credentials live in the Novu dashboard: Resend, SendGrid, SES, SMTP,
    Twilio, Termii ...);
  * without Novu → the built-in email path (core.mail.py SMTP, Resend, or
    SendGrid) remains active. If Novu is unconfigured, ``trigger`` returns
    status "disabled" and the caller uses the internal outbox path.

Subscriber ids are the AetherSchedule user UUID — one Novu subscriber per
user, created lazily with the email we already have. Duplicate suppression
for webhook replays is handled by callers via idempotency keys.

Docs: https://docs.novu.co/api-reference
"""
from __future__ import annotations

import os

import httpx

# Novu workflow identifiers AetherSchedule triggers (create the same workflow
# identifiers in your Novu dashboard; see docs/INTEGRATIONS.md).
NOVU_EVENTS = (
    "booking-confirmation",
    "booking-reminder",
    "booking-cancellation",
    "booking-rescheduled",
    "booking-payment-link",
    "payment-succeeded",
    "team-invitation",
    "account-security",
    "welcome",
    "email-verification",
    "password-reset",
    "organisation-notification",
)

# AetherSchedule template key -> Novu workflow identifier (1:1 by default).
EVENT_MAP = {name.replace("-", "_"): name for name in NOVU_EVENTS}


class NovuError(Exception):
    pass


def novu_api_url() -> str:
    return (os.environ.get("NOVU_API_URL") or "https://api.novu.co/v2").rstrip("/")


def novu_api_key() -> str:
    return os.environ.get("NOVU_API_KEY") or ""


def is_configured() -> bool:
    return bool(novu_api_key())


def _headers() -> dict:
    return {"Authorization": f"ApiKey {novu_api_key()}", "Content-Type": "application/json"}


def _request(method: str, path: str, *, json_body=None) -> dict | list:
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.request(method, f"{novu_api_url()}{path}",
                                  headers=_headers(), json=json_body)
    except httpx.HTTPError as exc:
        raise NovuError(f"Novu unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise NovuError(f"Novu {method} {path} -> {resp.status_code}: {resp.text[:200]}")
    if resp.status_code == 204 or not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        return {}


def upsert_subscriber(subscriber_id: str, email: str, phone: str = "", first_name: str = "") -> dict:
    """Create/update the Novu subscriber for one AetherSchedule user."""
    payload = {"subscriberId": subscriber_id, "email": email}
    if phone:
        payload["phone"] = phone
    if first_name:
        payload["firstName"] = first_name
    return _request("POST", "/subscribers", json_body=payload)


def trigger(workflow_id: str, subscriber_id: str, payload: dict, *, email: str = "",
            phone: str = "", transaction_id: str | None = None) -> dict:
    """Trigger a Novu workflow for one subscriber (idempotent via transactionId).

    Returns {status: "triggered" | "disabled", ...}. Novu rejects unknown
    workflow ids — callers that must not fail the booking flow should catch
    NovuError (helpers below already do).
    """
    if not is_configured():
        return {"status": "disabled"}
    body = {"name": workflow_id, "to": {"subscriberId": subscriber_id}, "payload": payload}
    if email:
        body["to"] = {"subscriberId": subscriber_id, "email": email}
    if phone:
        body["to"]["phone"] = phone
    if transaction_id:
        body["transactionId"] = transaction_id
    result = _request("POST", "/events/trigger", json_body=body)
    return {"status": "triggered", "novu": result}


def safe_trigger(workflow_id: str, subscriber_id: str, payload: dict, *, email: str = "",
                 phone: str = "", transaction_id: str | None = None) -> dict:
    """Trigger that never raises — logging failures for the error log instead."""
    try:
        result = trigger(workflow_id, subscriber_id, payload, email=email, phone=phone,
                         transaction_id=transaction_id)
        if result.get("status") == "triggered":
            _record("novu.triggered", workflow_id, subscriber_id)
        return result
    except NovuError as exc:
        _record("novu.error", workflow_id, subscriber_id, str(exc))
        return {"status": "error", "detail": str(exc)[:300]}


def _record(kind: str, workflow_id: str, subscriber_id: str, detail: str = "") -> None:
    """Best-effort error log entry (never blocks the caller)."""
    try:
        from apps.platform.models import IntegrationErrorLog

        IntegrationErrorLog.objects.create(
            provider="novu", kind=kind, message=f"{workflow_id}: {detail}"[:500],
            context={"subscriber_id": subscriber_id})
    except Exception:
        pass
