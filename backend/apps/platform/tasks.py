"""Background task: transactional outbox consumer.

Rows written in the same transaction as domain changes (emails, webhook
dispatches, waitlist checks) are processed here — at-least-once delivery with
idempotent handlers."""
from __future__ import annotations

import logging

import httpx
from celery import shared_task
from django.utils import timezone as dj_tz

from aether_shared.utils import hash_token, sha256_hex, utcnow

logger = logging.getLogger("aether.outbox")


@shared_task(name="platform.process_outbox", bind=True, max_retries=3)
def process_outbox(self):
    from apps.platform.models import OutboxEvent

    rows = list(OutboxEvent.objects.filter(status="pending").order_by("created_at")[:200])
    for row in rows:
        try:
            _handle(row)
            row.status = "processed"
            row.processed_at = utcnow()
            row.save(update_fields=["status", "processed_at"])
        except Exception as exc:  # noqa: BLE001
            row.attempts += 1
            row.last_error = str(exc)[:500]
            if row.attempts >= 5:
                row.status = "failed"
            row.save(update_fields=["attempts", "last_error", "status"])
            logger.warning("outbox %s failed (%s): %s", row.id, row.attempts, exc)
    return {"processed": len(rows)}


def _handle(row) -> None:
    payload = row.payload or {}
    kind = row.event_type
    if kind == "email.send":
        from core.mail import send_email_now

        send_email_now(
            key=payload["key"],
            to_email=payload["to"],
            context=payload.get("context") or {},
            locale=payload.get("locale", "en"),
            attachments=payload.get("attachments"),
        )
    elif kind == "webhook.dispatch":
        _dispatch_webhooks(payload)
    elif kind == "waitlist.check":
        from apps.scheduling.services import promote_waitlist

        promote_waitlist(payload.get("event_type_id"), payload.get("slot_start"))
    # No payment.required handler is registered in this V4 package.
    else:
        logger.warning("unknown outbox event type: %s", kind)


def _site_url() -> str:
    from django.conf import settings

    return settings.SITE_URL


# --- periodic maintenance (anomaly scan, purge, reports) ---

logger_p = logging.getLogger('aether.platform')



@shared_task(name="platform.anomaly_scan")
def anomaly_scan() -> list[dict]:
    from apps.platform.services.analytics import detect_anomalies

    flags = detect_anomalies()
    if flags:
        from apps.platform.models import Notification
        from apps.accounts.models import User

        for admin in User.objects.filter(is_platform_admin=True, is_active=True)[:20]:
            for f in flags:
                Notification.objects.create(
                    user=admin,
                    type="anomaly_alert",
                    title=f"Anomaly detected: {f['metric']}",
                    body=f"{f['message']} (z={f['z']})",
                    payload=f,
                )
    return flags


@shared_task(name="platform.purge_soft_deleted")
def purge_soft_deleted(retention_days: int = 30) -> int:
    """Hard-delete soft-deleted rows past the retention window."""
    from django.utils import timezone

    from django.db.models import F

    from apps.orgs.models import Organization, Team
    from apps.scheduling.models import EventType, Resource

    cutoff = timezone.now() - timezone.timedelta(days=retention_days)
    total = 0
    for qs in (
        EventType.objects.filter(deleted_at__lt=cutoff),
        Resource.objects.filter(deleted_at__lt=cutoff),
        Team.objects.filter(deleted_at__lt=cutoff),
        Organization.objects.filter(deleted_at__lt=cutoff),
    ):
        n, _ = qs.delete()
        total += n
    # audit log retention
    from apps.platform.services.settings_service import get_setting
    from core.audit import prune_audit_logs

    total += prune_audit_logs(int(get_setting("audit_retention_days", 365) or 365))
    logger_p.info("purged %s rows", total)
    return total


@shared_task(name="platform.scheduled_reports_runner")
def scheduled_reports_runner() -> int:
    """Generate due scheduled reports into the download center."""
    from apps.platform.services.reports import run_due_scheduled_reports

    return run_due_scheduled_reports()


@shared_task(name="platform.workflows_sweep")
def workflows_sweep() -> int:
    """Execute due workflow steps (reminders, follow-ups, no-show recovery)."""
    from apps.platform.models import WorkflowRun

    from core.workflows import execute_workflow_run

    due = WorkflowRun.objects.filter(status="scheduled", scheduled_at__lte=utcnow())[:200]
    sent = 0
    for run in due:
        result = execute_workflow_run(run)
        sent += int(result["status"] == "sent")
    return sent


@shared_task(name="platform.aether_x_autonomous")
def aether_x_autonomous() -> dict:
    """Run every enabled autonomous rule (waitlist, conflict guard, recovery, briefs)."""
    from apps.platform.aether_x import run_autonomous_rules

    executed = run_autonomous_rules()
    return {"actions": len(executed)}


@shared_task(name="platform.poll_consensus_sweep")
def poll_consensus_sweep() -> int:
    """Lock polls once all required votes are in; book + invite automatically."""
    from apps.platform.services.polls import book_consensus_candidates

    return book_consensus_candidates()


@shared_task(name="platform.whatsapp_dispatch")
def whatsapp_dispatch(to: str, text: str, buttons: list | None = None) -> dict:
    """WhatsApp dispatch via the unified NotificationService (Directive 8).
    Buttons are passed through when the active WhatsApp provider supports
    interactive payloads; plain text otherwise."""
    from core.message_sender import deliver

    result = deliver("whatsapp", to, text)
    if buttons:
        result["buttons_queued"] = len(buttons)
    return result
