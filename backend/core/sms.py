"""SMS delivery with pluggable providers — Twilio, Africa's Talking, Termii.

One function, ``send_sms()``, is the single entry point used by workflow
reminders and notifications. The provider is chosen with ``SMS_PROVIDER``
(``twilio`` | ``africastalking`` | ``termii``); when unset the code picks the
first fully configured provider. All credentials come from the environment —
nothing is hardcoded.

Ghana / Africa notes (verify current coverage + pricing with each provider):
  * Africa's Talking — strong Ghana coverage, sandbox + live accounts,
    sender ID must be registered (Ghana NCA approval) for alphanumeric IDs.
  * Termii — Nigeria/Ghana coverage, alphanumeric sender ID with approval.
  * Twilio — international numbers, needs approved alphanumeric sender or a
    short/long code; pricing is higher for African destinations.
Delivery charges and sender-ID rules change — check the provider console
before choosing a production default; the deployment default is whatever
provider has complete credentials, with SMS_PROVIDER forcing one.
"""
from __future__ import annotations

import os

import httpx

from aether_shared.utils import utcnow

AT_API = "https://api.africastalking.com/version1/messaging"
TERMII_API = "https://api.termii.com/api/sms/send"
TWILIO_API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"

SMS_PROVIDER_NAMES = ("twilio", "africastalking", "termii")


class SmsError(Exception):
    pass


def _env(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "")
        if value:
            return value
    return ""


def provider_configured(provider: str) -> bool:
    if provider == "twilio":
        return bool(_env("TWILIO_ACCOUNT_SID") and _env("TWILIO_AUTH_TOKEN") and _env("TWILIO_FROM_NUMBER"))
    if provider == "africastalking":
        return bool(_env("AFRICASTALKING_API_KEY", "AT_API_KEY") and _env("AFRICASTALKING_SENDER_ID", "AT_SENDER_ID"))
    if provider == "termii":
        return bool(_env("TERMII_API_KEY") and _env("TERMII_SENDER_ID"))
    return False


def active_provider() -> str | None:
    forced = os.environ.get("SMS_PROVIDER", "").strip().lower()
    if forced:
        return forced if provider_configured(forced) else None
    for provider in SMS_PROVIDER_NAMES:
        if provider_configured(provider):
            return provider
    return None


def send_sms(phone: str, text: str) -> dict:
    """Send one SMS through the configured provider.

    Returns {provider, status, detail}. Raises SmsError only for
    misconfiguration; network/API errors are reported in ``status`` so
    workflow sweeps keep running and retries stay in the caller's hands.
    """
    if not phone:
        return {"provider": None, "status": "skipped_no_number", "detail": ""}
    provider = active_provider()
    if not provider:
        return {"provider": None, "status": "skipped_not_configured", "detail": ""}
    try:
        if provider == "twilio":
            return _send_twilio(phone, text)
        if provider == "africastalking":
            return _send_africastalking(phone, text)
        if provider == "termii":
            return _send_termii(phone, text)
    except httpx.HTTPError as exc:
        return {"provider": provider, "status": "error", "detail": str(exc)[:300]}
    return {"provider": None, "status": "skipped_unknown_provider", "detail": provider}


def _send_twilio(phone: str, text: str) -> dict:
    sid = _env("TWILIO_ACCOUNT_SID")
    token = _env("TWILIO_AUTH_TOKEN")
    from_number = _env("TWILIO_FROM_NUMBER")
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            TWILIO_API.format(sid=sid), auth=(sid, token),
            data={"From": from_number, "To": phone, "Body": text[:1600]})
    return {"provider": "twilio",
            "status": "sent" if resp.status_code < 400 else "error",
            "detail": resp.json().get("sid", resp.text[:200]) if resp.status_code < 400 else resp.text[:200]}


def _send_africastalking(phone: str, text: str) -> dict:
    key = _env("AFRICASTALKING_API_KEY", "AT_API_KEY")
    sender = _env("AFRICASTALKING_SENDER_ID", "AT_SENDER_ID")
    username = _env("AFRICASTALKING_USERNAME", "AT_USERNAME")
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(AT_API,
                           headers={"apiKey": key, "Content-Type": "application/json",
                                    "Accept": "application/json"},
                           json={"username": username, "to": [phone], "message": text[:1600],
                                 "from": sender or None})
    ok = resp.status_code < 400
    sms_recipients = (resp.json() or {}).get("SMSMessageData", {}).get("Recipients", []) if ok else []
    return {"provider": "africastalking",
            "status": "sent" if ok and sms_recipients else ("error" if not ok else "error_no_recipient"),
            "detail": str(resp.json())[:200] if not (ok and sms_recipients) else "accepted"}


def _send_termii(phone: str, text: str) -> dict:
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(TERMII_API, json={
            "to": phone, "from": _env("TERMII_SENDER_ID"),
            "sms": text[:1600], "type": "plain", "channel": "generic",
            "api_key": _env("TERMII_API_KEY")})
    ok = resp.status_code < 400
    return {"provider": "termii", "status": "sent" if ok else "error", "detail": resp.text[:200] if not ok else "accepted"}


# quota accounting stays in core.workflows.sms_record_send — callers (which
# already import it) record quota after a successful send_sms().
