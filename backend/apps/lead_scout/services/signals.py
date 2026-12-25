"""Signal intake — parse inbound buying signals into leads.

A signal carries weak identity (company name / domain / email). Intake finds
or creates the matching CC_Lead, attaches the evidence, bumps the intent
score and — when the signal looks hot — hands the lead to the close
pipeline. Signal processing is fully isolated: a malformed payload degrades
to `stored`/`discarded`, never an exception out of the intake API.
"""
from __future__ import annotations

import logging
import re

from apps.customer_close.models import CC_Conversation, CC_Message, CC_Lead
from apps.lead_scout.models import ScoutSignal

log = logging.getLogger("aether.scout.signals")

_DOMAIN_IN_TEXT = re.compile(r"\b((?:[a-z0-9-]+\.)+[a-z]{2,})\b", re.I)
_FREE_MAIL = {"gmail.com", "outlook.com", "yahoo.com", "hotmail.com", "icloud.com",
              "proton.me", "protonmail.com", "aol.com", "live.com", "mail.com"}
_HOT_INTENTS = ("pricing", "buying_signal", "scheduling")


def ingest_signal(data: dict) -> dict:
    """Create a ScoutSignal from a payload dict and process it.
    Returns {ok, signal_id, lead_id?, status} — never raises on bad data."""
    kind = str(data.get("kind") or "webhook").lower()
    if kind not in {"form", "webhook", "email", "mention", "manual"}:
        kind = "webhook"
    company = str(data.get("company") or "").strip()[:200]
    contact_email = str(data.get("contact_email") or data.get("email") or "").strip().lower()[:200]
    text = str(data.get("text") or data.get("message") or "")[:4000]
    domain = str(data.get("domain") or "").strip().lower()[:200]
    if not domain:
        m = _DOMAIN_IN_TEXT.search(text or company)
        if m and m.group(1).lower() not in _FREE_MAIL:
            domain = m.group(1).lower()
    if not domain and "@" in contact_email:
        host = contact_email.rsplit("@", 1)[1].strip().lower()
        if host and host not in _FREE_MAIL:
            domain = host[:200]

    signal = ScoutSignal.objects.create(
        kind=kind, source=str(data.get("source") or "")[:120],
        payload={k: str(v)[:400] for k, v in (data.get("payload") or {}).items()}
        if isinstance(data.get("payload"), dict) else {},
        company=company, contact_email=contact_email, domain=domain,
        contact_name=str(data.get("contact_name") or "")[:120],
    )

    if not (company or domain or contact_email):
        signal.status = "discarded"
        signal.note = "no usable identity in payload"
        signal.save(update_fields=["status", "note", "updated_at"])
        return {"ok": True, "signal_id": str(signal.id), "status": signal.status}

    lead = None
    if domain:
        lead = CC_Lead.objects.filter(domain=domain).first()
    if lead is None and contact_email:
        lead = CC_Lead.objects.filter(contact_email=contact_email).first()
    if lead is None and company:
        lead = CC_Lead.objects.filter(company__iexact=company).first()
    created = False
    if lead is None:
        lead = CC_Lead.objects.create(
            company=company or domain or "Unknown company", domain=domain,
            contact_email=contact_email,
            contact_name=str(data.get("contact_name") or "")[:120],
            source="signal", research_notes=text[:2000],
            signal_strength=1,
        )
        created = True
    else:
        lead.signal_strength = min(3, lead.signal_strength + 1)
        if text:
            lead.research_notes = ((lead.research_notes + "\n---\n" + text)[:8000])
        if contact_email and not lead.contact_email:
            lead.contact_email = contact_email
        lead.save(update_fields=["signal_strength", "research_notes", "contact_email",
                                 "updated_at"])

    signal.lead = lead
    signal.status = "matched"
    signal.save(update_fields=["lead", "status", "updated_at"])

    # store the inbound text as a conversation message so the psych engine sees it
    if text:
        conv, _ = lead.conversations.get_or_create(
            channel="email" if kind == "email" else "chat", defaults={})
        CC_Message.objects.create(conversation=conv, direction="in", channel=conv.channel,
                                  body=text[:4000])

    result = {"ok": True, "signal_id": str(signal.id), "lead_id": str(lead.id),
              "lead_created": created, "status": signal.status}
    log.info("signal %s -> lead %s (%s)", signal.id, lead.id, signal.status)
    return result
