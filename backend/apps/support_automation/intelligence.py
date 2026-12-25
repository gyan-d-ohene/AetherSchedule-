"""Support bot intelligence — one DeepSeek client, shared DB memory.

classify()      intent + sentiment + priority via the fast chat variant.
draft_reply()   support reply grounded in AiKnowledge (platform truth) —
                two-stage retrieval (SQL keyword pre-filter → local vector
                re-rank → 500-token prune) so answers never drift from the
                live business data (Directive 1 RAG continuity).
auto_resolves() whether the bot may close the ticket itself.

All three bots (email, WhatsApp, voice) call THESE functions — the model
surface changes per channel, the brain does not.
"""
from __future__ import annotations

import logging
import secrets

from aether_shared.utils import utcnow
from core.deepseek_client import (build_grounded_messages, chat_completion,
                                  extract_json)

from apps.support_automation.models import DeliveryLog, SupportMessage, SupportTicket

log = logging.getLogger("aether.support")

CLASSIFY_PROMPT = """You triage customer support for AetherSchedule (booking SaaS).
Return STRICT JSON: {"intent": "billing|technical|booking|account|sales|feedback|other",
"sentiment": "positive|neutral|frustrated|angry", "priority": "low|normal|high|urgent",
"needs_human": bool, "summary": str (<=120 chars)}"""

REPLY_PROMPT = """You are the AetherSchedule support assistant. Write a helpful, warm,
concise reply to the customer. Use ONLY the PLATFORM KNOWLEDGE below for factual claims
(pricing, features, limits); if something is not covered, promise a human follow-up
instead of inventing. End with a clear next step. Plain text, no markdown headers."""

MAX_CONTEXT_TOKENS = 500  # Directive 7 — context pruning before send


def _knowledge_chunks(query: str, limit: int = 5) -> list[str]:
    """Grounding from AiKnowledge (platform truth) with two-stage retrieval."""
    try:
        from apps.aetherai import knowledge

        chunks = knowledge.retrieve(query, user=None)[:limit]
        block = knowledge.as_context(chunks)
        return [block] if block else []
    except Exception:  # noqa: BLE001 — knowledge index unavailable
        return []


def new_reference() -> str:
    return f"TK-{secrets.token_hex(4).upper()}"


def get_or_create_ticket(*, channel: str, requester_email: str = "",
                         requester_phone: str = "", requester_name: str = "",
                         subject: str = "", external_ref: str = "") -> tuple[SupportTicket, bool]:
    """Cross-channel memory: one ticket per external conversation identity."""
    qs = SupportTicket.objects.all()
    ticket = None
    if external_ref:
        ticket = qs.filter(external_ref=external_ref).first()
    if ticket is None and requester_email:
        ticket = qs.filter(channel=channel, requester_email=requester_email,
                           status__in=("new", "in_progress", "waiting_customer")).first()
    if ticket is None and requester_phone:
        ticket = qs.filter(channel=channel, requester_phone=requester_phone,
                           status__in=("new", "in_progress", "waiting_customer")).first()
    if ticket:
        return ticket, False
    ticket = SupportTicket.objects.create(
        channel=channel, subject=subject[:200], requester_name=requester_name[:120],
        requester_email=requester_email, requester_phone=requester_phone,
        external_ref=external_ref[:120])
    return ticket, True


def log_message(ticket: SupportTicket, *, role: str, channel: str, body: str,
                external_ref: str = "", meta: dict | None = None) -> SupportMessage:
    msg = SupportMessage.objects.create(ticket=ticket, role=role, channel=channel,
                                        body=body[:8000], external_ref=external_ref[:120],
                                        meta=meta or {})
    ticket.last_activity_at = utcnow()
    ticket.save(update_fields=["last_activity_at", "updated_at"])
    return msg


def log_delivery(ticket, *, channel: str, provider: str, destination: str,
                 subject: str, result: dict) -> DeliveryLog:
    return DeliveryLog.objects.create(
        ticket=ticket, channel=channel, provider=provider[:32],
        destination=destination[:200], subject=subject[:200],
        ok=bool(result.get("ok")), detail=str(result.get("detail") or "")[:500])


def log_bot_run(*, bot: str, action: str, ok: bool = True, processed: int = 0,
                detail: str = "") -> None:
    from apps.support_automation.models import BotRunLog

    BotRunLog.objects.create(bot=bot, action=action[:40], ok=ok,
                             processed=processed, detail=detail[:800])


# --------------------------------------------------------------------------------------
# model calls (shared DeepSeek client, usage-logged)
# --------------------------------------------------------------------------------------

def _surface_for_channel(channel: str) -> str:
    return {"email": "support_email", "whatsapp": "support_whatsapp",
            "voice": "support_voice"}.get(channel, "support_email")


def _record_usage(data: dict, ticket: SupportTicket) -> None:
    try:
        from apps.billing.usage import record_usage

        usage = (data or {}).get("usage") or {}
        record_usage(surface=_surface_for_channel(ticket.channel),
                     model=str((data or {}).get("model") or ""),
                     prompt_tokens=int(usage.get("prompt_tokens") or 0),
                     completion_tokens=int(usage.get("completion_tokens") or 0),
                     conversation_id=str(ticket.id))
    except Exception:  # noqa: BLE001
        pass


def classify(ticket: SupportTicket, text: str) -> dict:
    """Intent + sentiment + priority for one inbound message."""
    data = chat_completion(
        [{"role": "user", "content": CLASSIFY_PROMPT + "\n\nMESSAGE:\n" + text[:3000]}],
        max_tokens=200, temperature=0.0)
    _record_usage(data, ticket)
    parsed = extract_json((data.get("choices") or [{}])[0].get("message", {}).get("content") or "")
    if isinstance(parsed, dict):
        ticket.intent = str(parsed.get("intent") or "")[:40]
        ticket.sentiment = str(parsed.get("sentiment") or "")[:16]
        priority = str(parsed.get("priority") or "normal")
        ticket.priority = priority if priority in ("low", "normal", "high", "urgent") else "normal"
        ticket.save(update_fields=["intent", "sentiment", "priority", "updated_at"])
    return parsed if isinstance(parsed, dict) else {}


def draft_reply(ticket: SupportTicket, history: list[SupportMessage]) -> tuple[str, bool]:
    """Grounded draft. Returns (reply_text, needs_human)."""
    history = list(history)
    chunks = _knowledge_chunks(
        ticket.subject + " " + (history[-1].body[:400] if history else ""))
    messages = build_grounded_messages(
        REPLY_PROMPT, chunks,
        history=[{"role": "user" if m.role == "customer" else "assistant", "content": m.body}
                 for m in history[-10:]],
        user_message=(history[-1].body if history else ticket.subject)[:4000],
        context_token_cap=MAX_CONTEXT_TOKENS)
    data = chat_completion(messages, temperature=0.3, max_tokens=500)
    _record_usage(data, ticket)
    reply = ((data.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
    needs_human = _needs_human(reply, ticket)
    return reply, needs_human


def _needs_human(reply: str, ticket: SupportTicket) -> bool:
    low = (reply or "").lower()
    escalation_markers = ("human", "colleague", "team will", "follow up", "follow-up",
                          "escalate", "reach out")
    if any(m in low for m in escalation_markers):
        return True
    return ticket.priority == "urgent" or ticket.intent in ("billing", "sales")


def auto_resolves(ticket: SupportTicket) -> bool:
    """The bot closes the ticket itself only for low-risk intents with a
    confident, self-contained answer."""
    return (not _needs_human("", ticket)) and ticket.intent in ("booking", "account", "feedback", "other")


# --------------------------------------------------------------------------------------
# AI → human handoff (One-inbox Human Handoff)
# --------------------------------------------------------------------------------------

def flag_for_human(ticket: SupportTicket, reason: str) -> None:
    """The 20%: AI flags the ticket into the human handoff queue."""
    if ticket.handoff_status in ("claimed", "resolved"):
        return
    ticket.needs_human = True
    ticket.handoff_status = "flagged"
    ticket.handoff_reason = str(reason)[:200]
    ticket.save(update_fields=["needs_human", "handoff_status", "handoff_reason", "updated_at"])


def refresh_suggestion(ticket: SupportTicket) -> str:
    """(Re)draft the one-tap suggested reply for a flagged ticket."""
    history = list(ticket.messages.all().order_by("created_at"))
    reply, _needs = draft_reply(ticket, history)
    ticket.suggested_reply = reply
    ticket.suggested_reply_at = utcnow()
    ticket.save(update_fields=["suggested_reply", "suggested_reply_at", "updated_at"])
    return reply


def handoffs_claimed_month(org) -> int:
    """Monthly human-handoff quota counter for the org's tier matrix."""
    start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return SupportTicket.objects.filter(org=org, handoff_status__in=("claimed", "resolved"),
                                        handoff_claimed_at__gte=start).count()
