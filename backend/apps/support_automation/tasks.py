"""Support automation Celery tasks — run on the dedicated support-worker
queue (Directive 9)."""
from __future__ import annotations

import logging

from config.celery import app

log = logging.getLogger("aether.support.tasks")


@app.task(name="support.poll_email")
def poll_email() -> int:
    from apps.support_automation import bots

    try:
        return bots.poll_email()
    except Exception:  # noqa: BLE001
        log.exception("support email poll crashed")
        return 0


@app.task(name="support.process_whatsapp_payload")
def process_whatsapp_payload(payload: dict) -> int:
    """Async processing for WhatsApp webhooks (webhook endpoint enqueues,
    worker handles the DeepSeek latency)."""
    from apps.support_automation import bots

    try:
        provider = payload.get("_provider") or "waha"
        inbound = (bots.parse_meta_webhook(payload.get("_body") or {})
                   if provider == "meta" else bots.parse_waha_webhook(payload.get("_body") or {}))
        processed = 0
        for item in inbound:
            processed += bots.handle_whatsapp_inbound(**item)
        return processed
    except Exception:  # noqa: BLE001
        log.exception("whatsapp payload processing failed")
        return 0


@app.task(name="support.follow_up_escalations")
def follow_up_escalations() -> int:
    """Re-queue escalated tickets for operator attention (BI digest hook)."""
    from apps.support_automation.models import SupportTicket

    n = SupportTicket.objects.filter(escalated=True,
                                     status__in=("new", "in_progress")).count()
    log.info("escalated support tickets awaiting operators: %s", n)
    return n


@app.task(name="support.handoff_suggestion_sweep")
def handoff_suggestion_sweep(limit: int = 10) -> int:
    """Keep the handoff queue ready-to-send: flagged tickets without a
    (fresh) suggested reply get one drafted by the fast model."""
    from datetime import timedelta

    from aether_shared.utils import utcnow

    from apps.support_automation import intelligence
    from apps.support_automation.models import SupportTicket

    stale = utcnow() - timedelta(hours=6)
    flagged = SupportTicket.objects.filter(handoff_status="flagged").order_by("last_activity_at")
    done = 0
    for ticket in flagged[:limit]:
        if ticket.suggested_reply and ticket.suggested_reply_at and ticket.suggested_reply_at > stale:
            continue
        try:
            intelligence.refresh_suggestion(ticket)
            done += 1
        except Exception:  # noqa: BLE001
            log.exception("handoff suggestion failed ticket=%s", ticket.id)
    return done
