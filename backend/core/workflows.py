"""Configurable multi-step reminder workflows + SMS quota enforcement.

Workflow steps (per booking, derived from event type reminders JSON plus the
org defaults): 24h reminder, 1h reminder, post-meeting follow-up, no-show
recovery. Channels: email (always), sms and whatsapp (quota-gated).

The sweep Celery beat task (workflows_sweep) runs every 5 minutes, picks due
WorkflowRun rows and executes them; SmsUsage enforces the per-plan
sms_reminders_quota (-1 unlimited).
"""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings

from aether_shared.utils import utcnow


DEFAULT_STEPS = [
    {"key": "reminder_24h", "offset_minutes": 24 * 60, "channels": ["email"]},
    {"key": "reminder_1h", "offset_minutes": 60, "channels": ["email", "sms"]},
    {"key": "followup", "offset_minutes": -60, "channels": ["email"]},  # after the meeting ends
    {"key": "no_show_recovery", "offset_minutes": -24 * 60, "channels": ["email"]},
]


def event_type_steps(et) -> list[dict]:
    """Merged step plan: event type reminders override the org defaults."""
    base = {s["key"]: dict(s) for s in DEFAULT_STEPS}
    for r in getattr(et, "reminders", None) or []:
        offset = int(r.get("offset_minutes", 0))
        if offset > 0 and offset <= 24 * 60:
            base["reminder_1h"] = {"key": "reminder_1h", "offset_minutes": offset,
                                   "channels": r.get("channels") or ["email"]}
        elif offset > 24 * 60:
            base["reminder_24h"] = {"key": "reminder_24h", "offset_minutes": offset,
                                    "channels": r.get("channels") or ["email"]}
    return list(base.values())


def sms_quota_state(org) -> dict:
    """{limit, sent, remaining} for the current month. limit -1 = unlimited."""
    from apps.platform.models import SmsUsage

    from core.entitlements import limits_for_org

    limit = int(limits_for_org(org).get("sms_reminders_quota", 0))
    period = utcnow().strftime("%Y-%m")
    usage, _ = SmsUsage.objects.get_or_create(org=org, period=period, defaults={"sent": 0})
    return {"limit": limit, "sent": usage.sent, "remaining": None if limit < 0 else max(0, limit - usage.sent)}


def sms_allow_send(org) -> bool:
    state = sms_quota_state(org)
    return state["limit"] < 0 or state["sent"] < state["limit"]


def sms_record_send(org, count: int = 1) -> None:
    from apps.platform.models import SmsUsage

    period = utcnow().strftime("%Y-%m")
    usage, _ = SmsUsage.objects.get_or_create(org=org, period=period, defaults={"sent": 0})
    usage.sent += count
    usage.save(update_fields=["sent", "updated_at"])


def schedule_workflow_runs(booking) -> int:
    """Create the WorkflowRun rows for a newly confirmed booking (idempotent)."""
    from apps.platform.models import WorkflowRun

    created = 0
    for step in event_type_steps(booking.event_type):
        when = booking.starts_at + timedelta(minutes=int(step["offset_minutes"]))
        for channel in step["channels"]:
            _, was_created = WorkflowRun.objects.get_or_create(
                booking=booking, step_key=step["key"], channel=channel,
                defaults={"org": booking.org, "status": "scheduled", "scheduled_at": when},
            )
            created += int(was_created)
    return created


def cancel_workflow_runs(booking) -> int:
    from apps.platform.models import WorkflowRun

    n = 0
    for run in WorkflowRun.objects.filter(booking=booking, status="scheduled"):
        run.status = "skipped"
        run.detail = "booking cancelled"
        run.save(update_fields=["status", "detail"])
        n += 1
    return n


def _send_sms(org, booking, text: str) -> bool:
    """Send via the configured SMS provider (core/sms.py: Twilio,
    Africa's Talking or Termii — SMS_PROVIDER picks one)."""
    from core.sms import send_sms

    if not booking.attendee_phone:
        return False
    result = send_sms(booking.attendee_phone, text)
    if result.get("status") == "sent":
        sms_record_send(org)
        return True
    return False


def _send_whatsapp(org, booking, text: str) -> bool:
    from core.integrations.whatsapp import send_text
    from core.integrations.providers import IntegrationError

    if not booking.attendee_phone:
        return False
    try:
        send_text(booking.attendee_phone, text)
        return True
    except IntegrationError:
        return False


def _send_email(org, booking, key: str, context: dict) -> bool:
    from apps.platform.models import OutboxEvent

    OutboxEvent.objects.create(event_type="email.send", payload={
        "key": key, "to": booking.attendee_email, "locale": booking.org.default_locale or "en",
        "context": context,
    })
    return True


def execute_workflow_run(run) -> dict:
    """Send one scheduled workflow step. Returns {status, detail}."""
    from apps.platform.models import WorkflowRun

    booking = run.booking
    if booking.status in ("cancelled", "no_show") and run.step_key != "no_show_recovery":
        run.status, run.detail = "skipped", "booking no longer active"
        run.save(update_fields=["status", "detail"])
        return {"status": run.status, "detail": run.detail}

    when_local = booking.starts_at.strftime("%A, %d %B %Y, %H:%M")
    manage_url = f"{settings.SITE_URL}/booking/{booking.id}/manage"
    context = {"event_name": booking.event_type.name, "when_local": when_local,
               "attendee_name": booking.attendee_name, "manage_url": manage_url,
               "host_name": booking.host_user.name_for_display}
    ok = False
    if run.step_key in ("reminder_24h", "reminder_1h"):
        key = "booking_reminder"
    elif run.step_key == "followup":
        key = "booking_followup"
    else:
        key = "booking_no_show_recovery"

    if run.channel == "email":
        ok = _send_email(booking.org, booking, key, context)
    elif run.channel == "sms":
        if sms_allow_send(booking.org):
            text = (f"Reminder: {booking.event_type.name} at {when_local} ({booking.attendee_timezone}). "
                    f"Manage: {manage_url}" if run.step_key.startswith("reminder") else
                    f"Rebook any time: {manage_url}")
            ok = _send_sms(booking.org, booking, text)
        else:
            run.status, run.detail = "skipped", "sms quota exhausted"
            run.save(update_fields=["status", "detail"])
            return {"status": run.status, "detail": run.detail}
    elif run.channel == "whatsapp":
        ok = _send_whatsapp(booking.org, booking,
                            f"{booking.event_type.name} at {when_local}. Manage: {manage_url}")

    run.status = "sent" if ok else "failed"
    run.sent_at = utcnow() if ok else None
    run.detail = "" if ok else "send failed (gateway missing or rejected)"
    run.save(update_fields=["status", "sent_at", "detail"])
    return {"status": run.status, "detail": run.detail}
