"""Templated transactional email via Celery. Templates live in
notification_templates (key, locale) with {{var}} placeholders; missing rows
fall back to built-in defaults so the flow never breaks."""
from __future__ import annotations

import html as html_mod
import os
import re
from typing import Any

from django.conf import settings


def render_template(template: str, context: dict[str, Any]) -> str:
    def sub(match: re.Match) -> str:
        return str(context.get(match.group(1).strip(), ""))

    return re.sub(r"\{\{\s*([a-zA-Z0-9_.]+)\s*\}\}", sub, template)


def render_template_html(template: str, context: dict[str, Any]) -> str:
    """HTML variant of render_template: every substituted value is HTML-escaped
    so caller-supplied context (org names, inviter names, attendee input) can
    never inject markup into body_html. Values land either in text nodes or
    quoted href attributes, where html.escape(quote=True) is always safe."""
    escaped = {k: html_mod.escape(str(v), quote=True) for k, v in (context or {}).items()}
    return render_template(template, escaped)


DEFAULT_TEMPLATES: dict[str, dict[str, str]] = {
    "verify_email": {
        "subject": "Verify your email — {{site_name}}",
        "body_text": "Welcome to {{site_name}}!\n\nConfirm your email address:\n{{verify_url}}\n\nThis link expires in 48 hours.",
        "body_html": "<p>Welcome to <b>{{site_name}}</b>!</p><p><a href=\"{{verify_url}}\">Verify your email</a> (expires in 48 hours).</p>",
    },
    "reset_password": {
        "subject": "Reset your password — {{site_name}}",
        "body_text": "A password reset was requested for {{email}}.\n\n{{reset_url}}\n\nIf this wasn't you, ignore this email.",
        "body_html": "<p>A password reset was requested for <b>{{email}}</b>.</p><p><a href=\"{{reset_url}}\">Reset password</a></p><p>If this wasn't you, ignore this email.</p>",
    },
    "org_invitation": {
        "subject": "You're invited to join {{org_name}} on {{site_name}}",
        "body_text": "{{inviter_name}} invited you to join {{org_name}} as {{role}}.\n\n{{invite_url}}",
        "body_html": "<p><b>{{inviter_name}}</b> invited you to join <b>{{org_name}}</b> as {{role}}.</p><p><a href=\"{{invite_url}}\">Accept invitation</a></p>",
    },
    "booking_confirmation": {
        "subject": "Booking confirmed: {{event_name}} — {{when_local}}",
        "body_text": "Your booking is confirmed.\n\n{{event_name}}\nWhen: {{when_local}} ({{attendee_tz}})\nHost: {{host_name}}\nWhere: {{location}}\n\nManage: {{manage_url}}\nCalendar: {{ics_url}}",
        "body_html": "<p>Your booking is confirmed.</p><ul><li><b>{{event_name}}</b></li><li>When: {{when_local}} ({{attendee_tz}})</li><li>Host: {{host_name}}</li><li>Where: {{location}}</li></ul><p><a href=\"{{manage_url}}\">Manage booking</a> · <a href=\"{{ics_url}}\">Add to calendar</a></p>",
    },
    "booking_rescheduled": {
        "subject": "Booking rescheduled: {{event_name}} — {{when_local}}",
        "body_text": "Your booking was moved.\n\n{{event_name}}\nNew time: {{when_local}} ({{attendee_tz}})\n\nManage: {{manage_url}}",
        "body_html": "<p>Your booking was moved.</p><ul><li><b>{{event_name}}</b></li><li>New time: {{when_local}} ({{attendee_tz}})</li></ul><p><a href=\"{{manage_url}}\">Manage booking</a></p>",
    },
    "booking_cancelled": {
        "subject": "Booking cancelled: {{event_name}}",
        "body_text": "Your booking was cancelled.\n\n{{event_name}} — {{when_local}}\n{{reason}}",
        "body_html": "<p>Your booking was cancelled.</p><p>{{event_name}} — {{when_local}}</p><p>{{reason}}</p>",
    },
    "booking_reminder": {
        "subject": "Reminder: {{event_name}} — {{when_local}}",
        "body_text": "Upcoming: {{event_name}} at {{when_local}} ({{attendee_tz}}).\n\nManage: {{manage_url}}",
        "body_html": "<p>Upcoming: <b>{{event_name}}</b> at {{when_local}} ({{attendee_tz}}).</p><p><a href=\"{{manage_url}}\">Manage booking</a></p>",
    },
    "waitlist_promoted": {
        "subject": "A slot opened up: {{event_name}}",
        "body_text": "You're next on the waitlist and a slot is available: {{when_local}} ({{attendee_tz}}).\n\nClaim before {{expires_at}}:\n{{offer_url}}",
        "body_html": "<p>You're next on the waitlist and a slot is available: <b>{{when_local}}</b> ({{attendee_tz}}).</p><p><a href=\"{{offer_url}}\">Claim it before {{expires_at}}</a></p>",
    },
    "booking_followup": {
        "subject": "Thanks for meeting — {{event_name}}",
        "body_text": "Thanks for joining {{event_name}} with {{host_name}}.\n\nAny follow-ups? Reply to this email or book again: {{manage_url}}",
        "body_html": "<p>Thanks for joining <b>{{event_name}}</b> with {{host_name}}.</p><p><a href=\"{{manage_url}}\">Book again</a></p>",
    },
    "booking_no_show_recovery": {
        "subject": "We missed you — rebook {{event_name}}",
        "body_text": "We missed you at {{event_name}}. One click to rebook:\n{{manage_url}}",
        "body_html": "<p>We missed you at <b>{{event_name}}</b>.</p><p><a href=\"{{manage_url}}\">Rebook in one click</a></p>",
    },
    "booking_payment_link": {
        "subject": "Complete payment: {{event_name}} — {{amount}}",
        "body_text": "Your slot for {{event_name}} ({{when_local}}) is reserved.\nAmount: {{amount}}\nPay here: {{checkout_url}}\n\nManage: {{manage_url}}",
        "body_html": "<p>Your slot for <b>{{event_name}}</b> ({{when_local}}) is reserved.</p><p>Amount: {{amount}}</p><p><a href=\"{{checkout_url}}\">Complete payment</a> · <a href=\"{{manage_url}}\">Manage booking</a></p>",
    },
    "poll_booked": {
        "subject": "Consensus reached: {{event_name}} — {{when_local}}",
        "body_text": "Your group picked a time: {{when_local}}.\n\nManage: {{manage_url}}",
        "body_html": "<p>Your group picked <b>{{when_local}}</b> for {{event_name}}.</p><p><a href=\"{{manage_url}}\">Manage booking</a></p>",
    },
    "welcome_sequence": {
        "subject": "Welcome to {{site_name}}",
        "body_text": "Hi {{name}},\n\nYour workspace is ready. Create your first event type and share your booking link.\n\n{{site_url}}",
        "body_html": "<p>Hi {{name}},</p><p>Your workspace is ready. <a href=\"{{site_url}}\">Create your first event type</a> and share your booking link.</p>",
    },
}


def queue_email(
    *,
    key: str,
    to_email: str,
    context: dict[str, Any] | None = None,
    locale: str = "en",
    attachments: list[dict] | None = None,
    user_id: str | None = None,
) -> None:
    """Route a transactional email.

    Novu configured (NOVU_API_KEY) -> trigger the matching Novu workflow; Novu
    owns the email channel (Resend / SendGrid / SES / SMTP configured in the
    Novu dashboard). On any Novu error the outbox path is used instead, so
    mail still arrives. Without Novu, the outbox event is sent by
    process_outbox through EMAIL_PROVIDER (smtp | resend | sendgrid).
    """
    from apps.platform.models import OutboxEvent

    if not attachments:
        from core.notifications import EVENT_MAP, is_configured, safe_trigger

        if is_configured():
            workflow = EVENT_MAP.get(key, key.replace("_", "-"))
            result = safe_trigger(
                workflow,
                subscriber_id=user_id or to_email,
                payload=context or {},
                email=to_email,
                transaction_id=_dedupe_id(key, to_email, context),
            )
            if result.get("status") == "triggered":
                return
    OutboxEvent.objects.create(
        event_type="email.send",
        payload={
            "key": key,
            "to": to_email,
            "locale": locale,
            "context": context or {},
            "attachments": attachments or [],
            "user_id": user_id,
        },
    )


def load_template(key: str, locale: str) -> dict[str, str]:
    from apps.platform.models import NotificationTemplate

    row = NotificationTemplate.objects.filter(key=key, locale=locale).first()
    if not row:
        row = NotificationTemplate.objects.filter(key=key, locale="en").first()
    if row:
        return {"subject": row.subject, "body_html": row.body_html or "", "body_text": row.body_text or ""}
    return DEFAULT_TEMPLATES.get(key) or {"subject": key, "body_html": "", "body_text": key}


def send_email_now(*, key: str, to_email: str, context: dict[str, Any], locale: str = "en",
                   attachments: list[dict] | None = None) -> None:
    """Synchronous send used by the outbox consumer (and eager tests)."""
    import base64

    from django.core.mail import EmailMessage

    tpl = load_template(key, locale)
    ctx = {"site_name": _site_name(), "site_url": settings.SITE_URL, **(context or {})}
    subject = render_template(tpl["subject"], ctx)
    body_text = render_template(tpl["body_text"], ctx)
    body_html = render_template_html(tpl["body_html"], ctx)

    provider = os.environ.get("EMAIL_PROVIDER", "smtp").strip().lower()
    if provider == "resend":
        _send_resend(subject, to_email, body_text, body_html, attachments)
        return
    if provider == "sendgrid":
        _send_sendgrid(subject, to_email, body_text, body_html, attachments)
        return

    msg = EmailMessage(
        subject=subject,
        body=body_text or body_html,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[to_email],
    )
    for att in attachments or []:
        msg.attach(att["name"], base64.b64decode(att["content_b64"]), att.get("mime", "application/octet-stream"))
    msg.send()


def _dedupe_id(key: str, to_email: str, context: dict | None) -> str:
    """Stable idempotency key so Novu (and our outbox consumer) collapse
    duplicate sends from webhook/task retries for the same logical event."""
    import hashlib
    import json

    raw = json.dumps([key, to_email, (context or {}).get("booking_id") or ""], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def _site_name() -> str:
    try:
        from apps.platform.services.settings_service import get_setting

        return get_setting("site_name", "AetherSchedule")
    except Exception:
        return "AetherSchedule"


# --- direct email API providers ---------------------------------------------


def _send_resend(subject: str, to_email: str, body_text: str, body_html: str,
                 attachments: list[dict] | None = None) -> None:
    """Resend REST API (https://resend.com/docs/api-reference)."""
    import httpx

    api_key = os.environ.get("RESEND_API_KEY", "")
    if not api_key:
        raise RuntimeError("EMAIL_PROVIDER=resend requires RESEND_API_KEY.")
    payload: dict = {
        "from": settings.DEFAULT_FROM_EMAIL,
        "to": [to_email],
        "subject": subject,
        "text": body_text,
    }
    if body_html:
        payload["html"] = body_html
    if attachments:
        payload["attachments"] = [
            {"filename": a["name"], "content": a["content_b64"]} for a in attachments]
    resp = httpx.post("https://api.resend.com/emails",
                      headers={"Authorization": f"Bearer {api_key}"}, json=payload, timeout=20.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"Resend send failed ({resp.status_code}): {resp.text[:200]}")


def _send_sendgrid(subject: str, to_email: str, body_text: str, body_html: str,
                   attachments: list[dict] | None = None) -> None:
    """SendGrid v3 Mail Send (https://docs.sendgrid.com/api-reference/mail-send)."""
    import httpx

    api_key = os.environ.get("SENDGRID_API_KEY", "")
    if not api_key:
        raise RuntimeError("EMAIL_PROVIDER=sendgrid requires SENDGRID_API_KEY.")
    content = [{"type": "text/plain", "value": body_text}]
    if body_html:
        content.append({"type": "text/html", "value": body_html})
    payload = {
        "personalizations": [{"to": [{"email": to_email}]}],
        "from": {"email": settings.DEFAULT_FROM_EMAIL},
        "subject": subject,
        "content": content,
    }
    if attachments:
        payload["attachments"] = [
            {"filename": a["name"], "content": a["content_b64"], "type": a.get("mime", "application/octet-stream")}
            for a in attachments]
    resp = httpx.post("https://api.sendgrid.com/v3/mail/send",
                      headers={"Authorization": f"Bearer {api_key}"}, json=payload, timeout=20.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"SendGrid send failed ({resp.status_code}): {resp.text[:200]}")
