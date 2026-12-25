"""The three support bots — email (IMAP/SMTP), WhatsApp (Waha/Meta), voice
(Twilio + Whisper STT + Coqui TTS). One DeepSeek brain, one shared ticket
memory, one sender (core.message_sender).

Heavy ML deps (openai-whisper, TTS/Coqui) are OPTIONAL extras installed only
in the support-worker image (requirements-voice.txt); every import is lazy
and degrades gracefully to "transcription unavailable" behaviour.
"""
from __future__ import annotations

import email as email_lib
import email.policy
import logging

from django.conf import settings

from core import message_sender

from apps.support_automation import intelligence

log = logging.getLogger("aether.support.bots")


# --------------------------------------------------------------------------------------
# EMAIL BOT — poll IMAP, classify intent, draft + send via SMTP
# --------------------------------------------------------------------------------------

def poll_email(max_messages: int = 10) -> int:
    """One IMAP poll cycle. Credentials come from the runtime messaging store
    with deployment defaults from settings; the bot disables itself cleanly
    when IMAP is not configured."""
    from core.message_sender import _cfg, _secret

    host = _cfg("imap_host", getattr(settings, "IMAP_HOST", "") or "")
    user = _cfg("imap_user", getattr(settings, "SMTP_USER", "") or "")
    password = _secret("IMAP_PASSWORD") or getattr(settings, "SMTP_PASSWORD", "") or ""
    mailbox = _cfg("imap_mailbox", "INBOX")
    if not (host and user and password):
        intelligence.log_bot_run(bot="email", action="poll", processed=0,
                                 detail="imap not configured — bot idle")
        return 0
    try:
        from imaplib import IMAP4_SSL

        imap = IMAP4_SSL(host)
        imap.login(user, password)
        imap.select(mailbox)
        _, data = imap.search(None, "(UNSEEN)")
        ids = (data[0] or b"").split()[:max_messages]
        processed = 0
        for mid in ids:
            _, msg_data = imap.fetch(mid, "(RFC822)")
            raw = msg_data[0][1]
            processed += _handle_inbound_email(raw)
            imap.store(mid, "+FLAGS", "\\Seen")
        imap.logout()
        intelligence.log_bot_run(bot="email", action="poll", processed=processed)
        return processed
    except Exception as exc:  # noqa: BLE001
        log.warning("email poll failed: %s", exc)
        intelligence.log_bot_run(bot="email", action="poll", ok=False, detail=str(exc)[:400])
        return 0


def _handle_inbound_email(raw: bytes) -> int:
    msg = email_lib.message_from_bytes(raw, policy=email_lib.policy.default)
    from_addr = str(msg.get("From", ""))
    subject = str(msg.get("Subject", ""))[:200]
    body = ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.get_filename():
                body = part.get_content()
                break
    else:
        body = str(msg.get_content())
    text = body.strip()[:6000]
    if not text:
        return 0
    return handle_email_inbound(from_addr=from_addr, subject=subject, text=text,
                                external_ref=str(msg.get("Message-ID", ""))[:120])


def handle_email_inbound(*, from_addr: str, subject: str, text: str,
                         external_ref: str = "") -> int:
    """Public entry (also used by webhooks/tests): classify, draft, send."""
    addr = _extract_address(from_addr)
    name = _extract_name(from_addr)
    ticket, _created = intelligence.get_or_create_ticket(
        channel="email", requester_email=addr, requester_name=name,
        subject=subject or "(no subject)", external_ref=external_ref)
    intelligence.log_message(ticket, role="customer", channel="email", body=text,
                             external_ref=external_ref)
    intelligence.classify(ticket, text)
    history = list(ticket.messages.all())
    reply, needs_human = intelligence.draft_reply(ticket, history)
    intelligence.log_message(ticket, role="bot", channel="email", body=reply,
                             meta={"needs_human": needs_human})
    result = message_sender.send_email(addr, f"Re: {ticket.subject}", reply)
    intelligence.log_delivery(ticket, channel="email", provider=result.get("provider", "smtp"),
                              destination=addr, subject=ticket.subject, result=result)
    if not needs_human and intelligence.auto_resolves(ticket):
        ticket.status = "resolved"
        ticket.ai_handled = True
    else:
        ticket.status = "waiting_customer"
        if needs_human:
            ticket.escalated = True
            intelligence.flag_for_human(ticket, "reply promised follow-up / urgent")
    ticket.save(update_fields=["status", "ai_handled", "escalated", "updated_at"])
    return 1


def _extract_address(from_header: str) -> str:
    import re

    m = re.search(r"<([^>]+)>", from_header)
    return (m.group(1) if m else from_header).strip().lower()


def _extract_name(from_header: str) -> str:
    return from_header.split("<")[0].strip().strip('"')[:120]


# --------------------------------------------------------------------------------------
# WHATSAPP BOT — Waha / Meta Cloud API inbound → instant conversational support
# --------------------------------------------------------------------------------------

def handle_whatsapp_inbound(*, sender_phone: str, text: str, profile_name: str = "",
                            external_ref: str = "", media_url: str = "") -> int:
    ticket, _created = intelligence.get_or_create_ticket(
        channel="whatsapp", requester_phone=sender_phone, requester_name=profile_name,
        subject=(text or "WhatsApp conversation")[:200], external_ref=external_ref)
    intelligence.log_message(ticket, role="customer", channel="whatsapp", body=text,
                             external_ref=external_ref)
    intelligence.classify(ticket, text)
    reply, needs_human = intelligence.draft_reply(ticket, list(ticket.messages.all()))
    intelligence.log_message(ticket, role="bot", channel="whatsapp", body=reply,
                             meta={"needs_human": needs_human})
    result = message_sender.send_whatsapp(sender_phone, reply)
    intelligence.log_delivery(ticket, channel="whatsapp",
                              provider=result.get("provider", "waha"),
                              destination=sender_phone, subject="WhatsApp reply",
                              result=result)
    if not needs_human and intelligence.auto_resolves(ticket):
        ticket.status = "resolved"
        ticket.ai_handled = True
    else:
        intelligence.flag_for_human(ticket, "whatsapp needs human")
    ticket.save(update_fields=["status", "ai_handled", "escalated", "updated_at"])
    return 1


def parse_waha_webhook(payload: dict) -> list[dict]:
    """Normalise a WAHA webhook payload → list of inbound messages."""
    out = []
    for event in payload if isinstance(payload, list) else [payload]:
        body = (event or {}).get("body") or event or {}
        chat_id = str(body.get("from") or body.get("chatId") or "")
        text = str(body.get("text") or body.get("body") or "")
        if not chat_id or not text:
            continue
        out.append({"sender_phone": "+" + chat_id.split("@")[0].lstrip("+"),
                    "text": text, "external_ref": f"waha:{chat_id}"[:120],
                    "profile_name": str(body.get("_data", {}).get("notifyName", "") or "")[:120]})
    return out


def parse_meta_webhook(payload: dict) -> list[dict]:
    """Normalise a Meta WhatsApp Cloud webhook → list of inbound messages."""
    out = []
    for entry in (payload.get("entry") or []):
        for change in (entry.get("changes") or []):
            value = change.get("value") or {}
            for msg in (value.get("messages") or []):
                if msg.get("type") != "text":
                    continue
                out.append({
                    "sender_phone": "+" + str(msg.get("from") or "").lstrip("+"),
                    "text": str((msg.get("text") or {}).get("body") or ""),
                    "external_ref": f"meta:{msg.get('id', '')}"[:120],
                    "profile_name": str((value.get("contacts") or [{}])[0].get(
                        "profile", {}).get("name", "") or "")[:120],
                })
    return out


# --------------------------------------------------------------------------------------
# VOICE BOT — Twilio Voice + Whisper (STT) + Coqui TTS, real-time negotiation
# --------------------------------------------------------------------------------------

def transcribe_speech(wav_bytes: bytes) -> str:
    """Whisper STT (local, optional extra). Empty string when unavailable —
    the caller falls back to escalation instead of guessing."""
    try:
        import whisper  # type: ignore # noqa: F401 — optional support-worker extra

        import tempfile

        model = _whisper_model()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as fh:
            fh.write(wav_bytes)
            path = fh.name
        result = model.transcribe(path)
        return (result.get("text") or "").strip()
    except Exception as exc:  # noqa: BLE001 — whisper not installed / failed
        log.info("whisper unavailable: %s", exc)
        return ""


_WHISPER_MODEL = None


def _whisper_model():
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        import whisper  # type: ignore

        _WHISPER_MODEL = whisper.load_model("base")
    return _WHISPER_MODEL


def synthesize_speech(text: str, voice_profile: str = "") -> bytes | None:
    """Coqui TTS (local, optional extra). Returns wav bytes or None."""
    try:
        from TTS.api import TTS  # type: ignore — optional support-worker extra

        import io

        import torch  # type: ignore

        tts = _coqui_tts()
        buf = io.BytesIO()
        tts.tts_to_file(text=text[:1000], file_path=buf, speaker=None)
        return buf.getvalue()
    except Exception as exc:  # noqa: BLE001 — TTS not installed / failed
        log.info("coqui tts unavailable: %s", exc)
        return None


_COQUI = None


def _coqui_tts():
    global _COQUI
    if _COQUI is None:
        from TTS.api import TTS  # type: ignore

        _COQUI = TTS("tts_models/en/ljspeech/tacotron2-DDC")
    return _COQUI


def handle_voice_inbound(*, call_sid: str, from_number: str, transcript: str) -> dict:
    """One voice turn: ticket memory → DeepSeek reply → TTS wav for Twilio."""
    ticket, _created = intelligence.get_or_create_ticket(
        channel="voice", requester_phone=from_number,
        subject="Voice support call", external_ref=f"twilio:{call_sid}"[:120])
    if transcript:
        intelligence.log_message(ticket, role="customer", channel="voice", body=transcript,
                                 external_ref=call_sid)
        intelligence.classify(ticket, transcript)
    reply, needs_human = intelligence.draft_reply(ticket, list(ticket.messages.all()))
    intelligence.log_message(ticket, role="bot", channel="voice", body=reply,
                             meta={"needs_human": needs_human})
    if needs_human:
        intelligence.flag_for_human(ticket, "voice call needs human")
    wav = synthesize_speech(reply)
    ticket.save(update_fields=["status", "updated_at"])
    return {"reply": reply, "wav": wav, "needs_human": needs_human,
            "ticket": ticket.reference}


def voice_twiml_response(reply: str) -> str:
    """Build TwiML that speaks the bot reply and listens for the next turn."""
    import html as _html

    from django.conf import settings as dj

    action_url = f"{getattr(dj, 'SITE_URL', '')}/api/v1/support/voice/webhook"
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f"<Response>"
            f"<Say voice=\"Polly.Female\" _profile=\"coqui\">{_html.escape(reply[:1200])}</Say>"
            f"<Gather input=\"speech\" action=\"{action_url}\" language=\"en\" "
            f"speechTimeout=\"auto\"/>"
            f"</Response>")


def send_outbound_voice(*, to: str, script: str) -> dict:
    """Outbound negotiation call via the unified sender (Twilio Voice)."""
    result = message_sender.send_voice(to, script)
    ticket, _ = intelligence.get_or_create_ticket(
        channel="voice", requester_phone=to, subject="Outbound voice call",
        external_ref=f"outbound:{to}"[:120])
    intelligence.log_message(ticket, role="bot", channel="voice", body=script)
    intelligence.log_delivery(ticket, channel="voice", provider=result.get("provider", "twilio"),
                              destination=to, subject="Outbound call", result=result)
    return result
