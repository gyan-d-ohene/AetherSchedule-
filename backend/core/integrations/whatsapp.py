"""WhatsApp-first native booking — WhatsApp Cloud API client + message builders.

Outbound: session messages, booking confirmations, interactive quick-reply
buttons (reschedule / cancel / claim waitlist), payment links.
Inbound: the webhook route in apps.platform.api forwards payloads here;
handle_inbound() advances the conversational state machine (WhatsAppSession)
and answers confirm / reschedule / cancel / waitlist / payment intents.

Credentials (env): WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID,
WHATSAPP_VERIFY_TOKEN, WHATSAPP_API_VERSION (default v20.0).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta

import httpx

from aether_shared.utils import utcnow

from core.integrations.providers import IntegrationError

GRAPH = "https://graph.facebook.com"


def _config() -> dict:
    return {
        "token": os.environ.get("WHATSAPP_ACCESS_TOKEN", ""),
        "phone_id": os.environ.get("WHATSAPP_PHONE_NUMBER_ID", ""),
        "version": os.environ.get("WHATSAPP_API_VERSION", "v20.0"),
    }


def verify_token_matches(token: str) -> bool:
    expected = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
    return bool(expected) and token == expected


def send_text(to: str, body: str) -> dict:
    cfg = _config()
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            f"{GRAPH}/{cfg['version']}/{cfg['phone_id']}/messages",
            headers={"Authorization": f"Bearer {cfg['token']}"},
            json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": body}},
        )
    if resp.status_code >= 400:
        raise IntegrationError("whatsapp", f"send_text failed: {resp.text[:200]}")
    return resp.json()


def send_buttons(to: str, body: str, buttons: list[dict]) -> dict:
    """Interactive quick replies: [{"id": "...", "title": "..."}] (max 3)."""
    cfg = _config()
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            f"{GRAPH}/{cfg['version']}/{cfg['phone_id']}/messages",
            headers={"Authorization": f"Bearer {cfg['token']}"},
            json={
                "messaging_product": "whatsapp",
                "to": to,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": body[:1024]},
                    "action": {"buttons": [{"type": "reply", "reply": {"id": b["id"], "title": b["title"][:20]}} for b in buttons[:3]]},
                },
            },
        )
    if resp.status_code >= 400:
        raise IntegrationError("whatsapp", f"send_buttons failed: {resp.text[:200]}")
    return resp.json()


def send_payment_link(to: str, booking, checkout_url: str) -> dict:
    return send_text(to, (
        f"Please complete payment for {booking.event_type.name}:\n{checkout_url}\n\n"
        "Your slot is reserved until payment is confirmed."
    ))


def parse_inbound(payload: dict) -> list[dict]:
    """Cloud API webhook -> [{from, name, text, button_id}] messages."""
    out: list[dict] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for msg in value.get("messages") or []:
                item = {
                    "from": msg.get("from", ""),
                    "name": ((msg.get("profile") or {}).get("name") or ""),
                    "text": "",
                    "button_id": "",
                }
                if msg.get("type") == "text":
                    item["text"] = (msg.get("text") or {}).get("body", "")
                elif msg.get("type") == "interactive":
                    reply = (msg.get("interactive") or {}).get("button_reply") or {}
                    item["button_id"] = reply.get("id", "")
                    item["text"] = reply.get("title", "")
                out.append(item)
    return out


BOOKING_NOT_FOUND = "I couldn't find an active booking for you. Book again from the booking page or reply with your booking reference."


def handle_inbound(message: dict) -> str:
    """Advance the two-way conversation. Returns the reply text sent (for tests/logs)."""
    from apps.orgs.models import Organization
    from apps.platform.models import WhatsAppSession
    from apps.scheduling.models import Booking

    phone = message["from"]
    button_id = message.get("button_id") or ""
    text = (message.get("text") or "").strip()

    session, _ = WhatsAppSession.objects.get_or_create(phone=phone)
    context = session.context or {}

    # --- direct button actions ------------------------------------------------
    if button_id.startswith("confirm:"):
        booking = Booking.objects.filter(id=button_id.split(":", 1)[1], attendee_phone__endswith=phone[-9:]).first()
        if booking and booking.status == "pending_approval":
            booking.status = "confirmed"
            booking.approved_at = utcnow()
            booking.save(update_fields=["status", "approved_at"])
            return _booking_confirmed_text(booking)
        return "That booking is no longer awaiting confirmation."

    if button_id.startswith("cancel:"):
        booking = Booking.objects.filter(id=button_id.split(":", 1)[1], attendee_phone__endswith=phone[-9:]).first()
        if booking and booking.status in ("confirmed", "pending_approval", "hold"):
            from apps.scheduling.services import cancel_booking_guest

            cancel_booking_guest(booking, reason="Cancelled via WhatsApp")
            return f"Your {booking.event_type.name} on {booking.starts_at:%d %b %H:%M} UTC has been cancelled."
        return BOOKING_NOT_FOUND

    if button_id.startswith("reschedule:"):
        booking = Booking.objects.filter(id=button_id.split(":", 1)[1], attendee_phone__endswith=phone[-9:]).first()
        if not booking:
            return BOOKING_NOT_FOUND
        from core.engine_client import engine_request
        from core.securetokens import issue_management_token

        slots = engine_request("GET", "/slots", params={"event_type_id": str(booking.event_type_id),
                                                        "from": (utcnow() + timedelta(days=1)).isoformat(),
                                                        "to": (utcnow() + timedelta(days=14)).isoformat()})
        options = (slots.get("available") or [])[:3]
        if not options:
            return "No alternative slots in the next two weeks. Reply LATER and we will check again."
        session.booking = booking
        context.update({"stage": "reschedule_pick", "booking_id": str(booking.id),
                        "reschedule_token": issue_management_token(str(booking.id)), "slots": options})
        session.context = context
        session.save(update_fields=["context", "booking"])
        lines = [f"{i + 1}. {opt['start_local']}" for i, opt in enumerate(options)]
        return "Pick a new time:\n" + "\n".join(lines) + "\n\nReply with a number (1-3)."

    if button_id.startswith("claim:"):
        from apps.scheduling.services import claim_waitlist_offer_by_token

        return claim_waitlist_offer_by_token(button_id.split(":", 1)[1], phone)

    # --- conversational stages -------------------------------------------------
    stage = context.get("stage")
    if stage == "reschedule_pick" and text.isdigit():
        options = context.get("slots") or []
        idx = int(text) - 1
        if idx < 0 or idx >= len(options):
            return "Reply with a number between 1 and 3."
        chosen = options[idx]
        booking_id = context.get("booking_id")
        from core.engine_client import engine_request

        engine_request("POST", f"/bookings/{booking_id}/reschedule",
                       json_body={"start": chosen["start"]},
                       params={"t": context.get("reschedule_token", "")})
        session.context = {}
        session.save(update_fields=["context"])
        return f"Done! Your meeting moved to {chosen['start_local']}. A confirmation email is on the way."

    if text.upper() in ("CANCEL", "STOP"):
        session.context = {}
        session.save(update_fields=["context"])
        return "No problem — the conversation is closed. Reply HELP any time."

    if text.upper() in ("HELP", "HI", "HELLO"):
        return ("Hi! I can help with your bookings: reply RESCHEDULE, CANCEL or STATUS. "
                "For anything else, use the booking page link in your confirmation email.")

    if text.upper() == "STATUS":
        booking = _latest_booking(phone)
        if not booking:
            return BOOKING_NOT_FOUND
        return (f"{booking.event_type.name}: {booking.starts_at:%a %d %b %Y, %H:%M} ({booking.attendee_timezone}) — "
                f"status {booking.status}.")

    if text.upper() == "RESCHEDULE":
        booking = _latest_booking(phone)
        if not booking:
            return BOOKING_NOT_FOUND
        return send_buttons(phone, f"Reschedule {booking.event_type.name} on {booking.starts_at:%d %b %H:%M}?",
                            [{"id": f"reschedule:{booking.id}", "title": "Reschedule"},
                             {"id": f"cancel:{booking.id}", "title": "Cancel"}]) and ""

    if text.upper() == "CANCEL":
        booking = _latest_booking(phone)
        if not booking:
            return BOOKING_NOT_FOUND
        return send_buttons(phone, f"Cancel {booking.event_type.name} on {booking.starts_at:%d %b %H:%M}?",
                            [{"id": f"cancel:{booking.id}", "title": "Yes, cancel it"},
                             {"id": "noop", "title": "Keep it"}]) and ""

    return "I didn't catch that. Reply RESCHEDULE, CANCEL, STATUS or HELP."


def _latest_booking(phone: str):
    from apps.scheduling.models import Booking

    suffix = phone[-9:]
    return (Booking.objects.filter(attendee_phone__endswith=suffix,
                                   status__in=("hold", "pending_approval", "confirmed"))
            .order_by("starts_at").first())


def _booking_confirmed_text(booking) -> str:
    return (f"Confirmed: {booking.event_type.name} on {booking.starts_at:%a %d %b %Y, %H:%M} "
            f"({booking.attendee_timezone}). See you there!")
