"""NotificationService — the platform's ONE message sender (Directive 8).

A single abstracted interface for every outbound channel:

    NotificationService.deliver(channel, to, text, ...)
    channels: email | whatsapp | sms | voice

Provider credentials come from the Bootstrap Store / Admin Dashboard
(encrypted RuntimeConfig) — never from .env files — so operators swap
providers without touching business logic:

    EMAIL      SMTP via the Django email backend (settings.EMAIL_*)
    WHATSAPP   WAHA (self-hosted gateway) or Meta WhatsApp Cloud API
               (runtime: whatsapp.provider = waha | meta)
    SMS        carrier abstraction in core/sms.py (single active provider)
    VOICE      Twilio Voice REST (used by the support voice bot)

Every delivery returns a result dict {"ok", "channel", "provider", "detail"}
and emits an audit event; support-automation bots additionally persist
DeliveryLog rows tied to the originating SupportTicket for full auditability.
"""
from __future__ import annotations

import logging

from django.conf import settings

log = logging.getLogger("aether.message_sender")

CHANNELS = ("email", "whatsapp", "sms", "voice")


# --------------------------------------------------------------------------------------
# runtime credentials (Bootstrap Store / Admin Dashboard)
# --------------------------------------------------------------------------------------

def _cfg(key: str, default: str = "") -> str:
    try:
        from aether_shared import runtime_config

        val = runtime_config.get_config(f"messaging.{key}", None)
        return str(val) if val not in (None, "") else default
    except Exception:  # noqa: BLE001
        return default


def _secret(key: str) -> str:
    try:
        from aether_shared import runtime_config

        return (runtime_config.get_secret(key, "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def whatsapp_provider() -> str:
    return (_cfg("whatsapp_provider", "waha") or "waha").strip().lower()


def status() -> dict:
    return {
        "email": bool(getattr(settings, "EMAIL_HOST", "")) or settings.DEBUG,
        "whatsapp": {
            "provider": whatsapp_provider(),
            "waha_base_url": _cfg("waha_base_url"),
            "meta_phone_id": _cfg("meta_phone_id"),
            "configured": _whatsapp_ready(),
        },
        "sms": _sms_status(),
        "voice": {
            "provider": "twilio",
            "configured": bool(_secret("TWILIO_ACCOUNT_SID") and _secret("TWILIO_AUTH_TOKEN")),
        },
    }


def _sms_status() -> dict:
    try:
        from core import sms as _sms

        return {"active_provider": _sms.active_provider()}
    except Exception:  # noqa: BLE001
        return {"active_provider": None}


def _whatsapp_ready() -> bool:
    if whatsapp_provider() == "meta":
        return bool(_secret("META_WHATSAPP_TOKEN") and _cfg("meta_phone_id"))
    return bool(_cfg("waha_base_url"))


# --------------------------------------------------------------------------------------
# channels
# --------------------------------------------------------------------------------------

def send_email(to: str, subject: str, text: str, *, html: str = "") -> dict:
    from django.core.mail import EmailMessage

    msg = EmailMessage(subject=subject or "(no subject)", body=text or html,
                       from_email=settings.DEFAULT_FROM_EMAIL, to=[to])
    if html and text:
        msg.content_subtype = "html"
        msg.body = html
    msg.send()
    return {"ok": True, "channel": "email", "provider": "smtp", "detail": "sent"}


def send_whatsapp(to: str, text: str, *, media_url: str = "") -> dict:
    provider = whatsapp_provider()
    if provider == "meta":
        return _send_whatsapp_meta(to, text, media_url)
    return _send_whatsapp_waha(to, text, media_url)


def _send_whatsapp_waha(to: str, text: str, media_url: str) -> dict:
    import httpx

    base = _cfg("waha_base_url").rstrip("/")
    if not base:
        return {"ok": False, "channel": "whatsapp", "provider": "waha",
                "detail": "messaging.waha_base_url not configured"}
    session = _cfg("waha_session", "default")
    key = _secret("WAHA_API_KEY")
    headers = {"X-Api-Key": key} if key else {}
    payload = {"chatId": _wa_chat_id(to), "text": text, "session": session}
    if media_url:
        payload["media"] = media_url
    resp = httpx.post(f"{base}/api/sendText", json=payload, headers=headers, timeout=20)
    ok = resp.status_code < 400
    return {"ok": ok, "channel": "whatsapp", "provider": "waha",
            "detail": "sent" if ok else f"waha error {resp.status_code}"}


def _send_whatsapp_meta(to: str, text: str, media_url: str) -> dict:
    import httpx

    token = _secret("META_WHATSAPP_TOKEN")
    phone_id = _cfg("meta_phone_id")
    if not (token and phone_id):
        return {"ok": False, "channel": "whatsapp", "provider": "meta",
                "detail": "META_WHATSAPP_TOKEN / messaging.meta_phone_id not configured"}
    payload = {"messaging_product": "whatsapp", "to": to.lstrip("+"),
               "type": "text", "text": {"body": text}}
    resp = httpx.post(f"https://graph.facebook.com/v20.0/{phone_id}/messages",
                      headers={"Authorization": f"Bearer {token}"}, json=payload, timeout=20)
    ok = resp.status_code < 400
    return {"ok": ok, "channel": "whatsapp", "provider": "meta",
            "detail": "sent" if ok else f"meta error {resp.status_code}: {resp.text[:200]}"}


def _wa_chat_id(to: str) -> str:
    digits = "".join(c for c in to if c.isdigit())
    return f"{digits}@c.us"


def send_sms(to: str, text: str) -> dict:
    from core import sms as _sms

    result = _sms.send_sms(to, text)
    return {"ok": bool(result.get("ok", result.get("status") == "sent")),
            "channel": "sms", "provider": str(result.get("provider") or "unknown"),
            "detail": str(result.get("detail") or result)[:200]}


def send_voice(to: str, script: str, *, from_number: str = "") -> dict:
    """Place an outbound Twilio Voice call that reads `script` (TwiML <Say>).

    The support voice bot streams the negotiation; this is the simple
    one-shot outbound used for reminders and scripted closings."""
    import html as _html

    import httpx

    sid = _secret("TWILIO_ACCOUNT_SID")
    token = _secret("TWILIO_AUTH_TOKEN")
    if not (sid and token):
        return {"ok": False, "channel": "voice", "provider": "twilio",
                "detail": "TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN not configured"}
    from_number = from_number or _cfg("twilio_from_number")
    if not from_number:
        return {"ok": False, "channel": "voice", "provider": "twilio",
                "detail": "messaging.twilio_from_number not configured"}
    twiml = (f"<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
             f"<Response><Say>{_html.escape(script[:2000])}</Say></Response>")
    try:
        resp = httpx.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json",
            data={"To": to, "From": from_number, "Twiml": twiml},
            auth=(sid, token), timeout=20)
        ok = resp.status_code < 400
        return {"ok": ok, "channel": "voice", "provider": "twilio",
                "detail": "queued" if ok else f"twilio error {resp.status_code}: {resp.text[:200]}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "channel": "voice", "provider": "twilio", "detail": str(exc)[:200]}


# --------------------------------------------------------------------------------------
# unified entry point
# --------------------------------------------------------------------------------------

def deliver(channel: str, to: str, text: str, *, subject: str = "",
            media_url: str = "", from_number: str = "") -> dict:
    """The ONE function business logic calls. Channel is a string so new
    transports can be swapped in without touching callers."""
    channel = (channel or "").strip().lower()
    if channel not in CHANNELS:
        return {"ok": False, "channel": channel, "provider": "none",
                "detail": f"unknown channel {channel!r}"}
    try:
        if channel == "email":
            result = send_email(to, subject or "(AetherSchedule)", text)
        elif channel == "whatsapp":
            result = send_whatsapp(to, text, media_url=media_url)
        elif channel == "sms":
            result = send_sms(to, text)
        else:
            result = send_voice(to, text, from_number=from_number)
    except Exception as exc:  # noqa: BLE001 — a failed send must never crash a flow
        log.warning("deliver(%s) failed: %s", channel, exc)
        result = {"ok": False, "channel": channel, "provider": "unknown",
                  "detail": str(exc)[:200]}
    try:
        from core.audit import audit

        audit("message.delivered", target_type="message", metadata={
            "channel": channel, "provider": result.get("provider"),
            "ok": result.get("ok"), "to_domain": to.split("@")[-1][:80],
        })
    except Exception:  # noqa: BLE001
        pass
    return result
