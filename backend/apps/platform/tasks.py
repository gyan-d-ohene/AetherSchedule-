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


def _dispatch_webhooks(payload: dict) -> None:
    from apps.platform.models import Webhook, WebhookDelivery

    org_id = payload.get("org_id")
    event = payload.get("event")
    if not org_id or not event:
        return
    hooks = Webhook.objects.filter(org_id=org_id, is_active=True)
    for hook in hooks:
        subscribed = hook.events or []
        if subscribed and event not in subscribed:
            continue
        delivery = WebhookDelivery.objects.create(
            webhook=hook, event_type=event, payload=payload, attempts=0
        )
        deliver_webhook.delay(str(delivery.id))


def _webhook_signing_key(hook) -> bytes:
    """Decrypt the stored signing secret; hash fallback for rows without it."""
    from cryptography.fernet import Fernet, InvalidToken
    from django.conf import settings

    if hook.secret_enc:
        try:
            f = Fernet(settings.FERNET_KEY.encode())
            return f.decrypt(bytes(hook.secret_enc))
        except (InvalidToken, Exception):
            pass
    return hook.secret_hash.encode()


@shared_task(name="platform.deliver_webhook", bind=True, max_retries=6)
def deliver_webhook(self, delivery_id: str):
    """HMAC-signed delivery with exponential backoff retries."""
    import hashlib
    import hmac as hmac_mod
    import json as jsonlib

    from apps.platform.models import Webhook, WebhookDelivery

    delivery = WebhookDelivery.objects.select_related("webhook").filter(id=delivery_id).first()
    if not delivery or delivery.delivered_at:
        return
    hook = delivery.webhook
    if not hook.is_active:
        return
    # 4.1: SSRF re-check at delivery time — DNS can be re-aimed between
    # creation and delivery (DNS rebinding); private/metadata targets must
    # never receive a signed payload.
    from apps.devplatform.api_resources import validate_outbound_url

    try:
        validate_outbound_url(hook.url)
    except ValueError:
        # Permanent block — do not retry; the delivery is marked failed.
        delivery.response_status = 0
        delivery.response_body = "blocked: webhook target resolves to a forbidden address"
        delivery.last_error = delivery.response_body
        delivery.status = "dead"
        delivery.next_retry_at = None
        delivery.save(update_fields=["response_status", "response_body", "last_error", "status", "next_retry_at"])
        return
    body = jsonlib.dumps(
        {
            "event": delivery.event_type,
            "created_at": delivery.created_at.isoformat(),
            "data": delivery.payload.get("booking") or delivery.payload,
        },
        separators=(",", ":"),
    ).encode()

    # The signing secret is stored Fernet-encrypted (shown once at creation).
    key = _webhook_signing_key(hook)
    signature = hmac_mod.new(key, body, hashlib.sha256).hexdigest()

    attempts = delivery.attempts + 1
    try:
        resp = httpx.post(
            hook.url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Aether-Event": delivery.event_type,
                "X-Aether-Signature": f"sha256={signature}",
                "X-Aether-Delivery": str(delivery.id),
            },
            timeout=10.0,
        )
        delivery.response_status = resp.status_code
        delivery.response_body = resp.text[:2000]
        delivery.attempts = attempts
        if 200 <= resp.status_code < 300:
            delivery.delivered_at = utcnow()
            delivery.next_retry_at = None
        else:
            raise RuntimeError(f"webhook target returned {resp.status_code}")
    except Exception as exc:  # noqa: BLE001
        delivery.attempts = attempts
        backoff = min(3600, 2 ** attempts * 30)
        delivery.next_retry_at = utcnow() + dj_tz.timedelta(seconds=backoff)
        delivery.save(update_fields=["attempts", "next_retry_at", "response_status", "response_body"])
        raise self.retry(countdown=backoff, exc=exc) from exc
    delivery.save(update_fields=["attempts", "response_status", "response_body", "delivered_at", "next_retry_at"])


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


# --------------------------------------------------------------------------------------
# integrations (2.1): token refresh, delta sync, calendar write-back, watches
# --------------------------------------------------------------------------------------


@shared_task(name="platform.integrations_token_refresh")
def integrations_token_refresh() -> dict:
    """Rotate OAuth tokens expiring within 15 minutes; mark expired accounts."""
    from apps.platform.models import ConnectedAccount

    from core.integrations import providers as prov
    from core.crypto import decrypt_secret, encrypt_secret

    refreshed, expired = 0, 0
    now = utcnow()
    soon = now + dj_tz.timedelta(minutes=15)
    from core.integrations import nango as nango_mod

    for account in ConnectedAccount.objects.filter(revoked_at__isnull=True):
        try:
            if not account.token_expires_at or account.token_expires_at > soon:
                continue
            if getattr(account, "source", "direct") == "nango":
                # Nango manages provider refresh; re-pull the current credentials.
                if nango_mod.is_configured():
                    connection = nango_mod.get_connection(account.provider, account.nango_connection_id)
                    nango_mod.apply_connection(account, connection)
                    account.save(update_fields=["access_token_enc", "refresh_token_enc",
                                                "token_expires_at", "status",
                                                "last_refresh_error", "updated_at"])
                    refreshed += 1
                    continue
                # Nango configured but this deployment lost the env keys.
                account.status = "expired"
                account.last_refresh_error = "Nango credentials missing for token refresh."
                account.save(update_fields=["status", "last_refresh_error", "updated_at"])
                expired += 1
                continue
            refresh_value = decrypt_secret(account.refresh_token_enc)
            if not refresh_value:
                account.status = "expired"
                account.save(update_fields=["status", "updated_at"])
                expired += 1
                continue
            payload = prov.refresh_token(account.provider, refresh_value)
            if payload.get("access_token"):
                account.access_token_enc = encrypt_secret(payload["access_token"])
                if payload.get("refresh_token"):
                    account.refresh_token_enc = encrypt_secret(payload["refresh_token"])
                account.token_expires_at = prov.expires_at_from(payload)
                account.status = "connected"
                account.last_refresh_error = ""
                account.save(update_fields=["access_token_enc", "refresh_token_enc",
                                            "token_expires_at", "status", "last_refresh_error", "updated_at"])
                refreshed += 1
        except Exception as exc:  # noqa: BLE001
            account.last_refresh_error = str(exc)[:500]
            account.save(update_fields=["last_refresh_error", "updated_at"])
            logger.warning("token refresh failed for account %s: %s", account.id, exc)
    return {"refreshed": refreshed, "expired": expired}


@shared_task(name="platform.integrations_delta_sync")
def integrations_delta_sync(account_id: str | None = None) -> dict:
    """Delta-sync every conflict-checking account; refresh mirrored busy blocks."""
    from apps.platform.models import ConnectedAccount

    from core.integrations import calendar_sync

    qs = ConnectedAccount.objects.filter(revoked_at__isnull=True, check_conflicts=True)
    if account_id:
        qs = qs.filter(id=account_id)
    results = []
    for account in qs:
        stats = calendar_sync.delta_sync_account(account)
        results.append({"account": str(account.id), "provider": account.provider, **stats})
    return {"accounts": len(results), "results": results}


@shared_task(name="platform.calendar_mirror_sync")
def calendar_mirror_sync(booking_id: str, action: str = "create") -> dict:
    """Create/update/delete the mirrored event on the host's primary calendar."""
    from apps.scheduling.models import Booking

    from core.integrations import calendar_sync

    booking = (Booking.objects.select_related("event_type", "host_user", "mirror_account")
               .filter(id=booking_id).first())
    if not booking or not booking.mirror_account:
        return {"skipped": True}
    account = booking.mirror_account
    if account.revoked_at is not None:
        return {"skipped": True, "reason": "account revoked"}
    host_name = booking.host_user.name_for_display
    et = booking.event_type
    if action == "create":
        ext_id = calendar_sync.calendar_create_event(account, booking, et, host_name)
        if ext_id:
            booking.mirror_event_id = ext_id
            booking.save(update_fields=["mirror_event_id"])
        return {"created": bool(ext_id)}
    if action == "update" and booking.mirror_event_id:
        return {"updated": calendar_sync.calendar_update_event(account, booking, et, host_name, booking.mirror_event_id)}
    if action == "delete" and booking.mirror_event_id:
        ok = calendar_sync.calendar_delete_event(account, booking.mirror_event_id)
        if ok:
            booking.mirror_event_id = ""
            booking.save(update_fields=["mirror_event_id"])
        return {"deleted": ok}
    return {"skipped": True}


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
    from core.integrations import whatsapp

    if buttons:
        return whatsapp.send_buttons(to, text, buttons)
    return whatsapp.send_text(to, text)
