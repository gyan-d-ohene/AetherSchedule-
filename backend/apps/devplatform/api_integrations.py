"""Slack bot connector + embeddable widget config (features 67 / 99).

Slack slash commands (feature 67):
  /aether-slots [event type name or id] [when]  -> top 5 open slots
  /aether-book <event_type_id> <ISO start> <email> -> booking (policy engine applies)
Request authenticity via Slack's signing secret (HMAC-SHA256 over
`v0:timestamp:body`), stored encrypted per connector. The connector resolves
the org through its slack_team_id — a business can book straight from a
channel with an AI assistant-grade policy envelope (quiet hours, caps).

Widget config (feature 99):
  GET /api/v1/dev/widget/config with a publishable key (pk_live_/pk_test_)
  returns the public booking surface configuration for the <script> embed.
"""
from __future__ import annotations

import hashlib
import hmac as hmac_mod
import json as jsonlib

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import utcnow

from apps.devplatform.auth import DevAuthError, resolve_dev_context
from apps.devplatform.errors import error_payload
from apps.devplatform.models import McpConnector


def _decrypt(value) -> str | None:
    if not value:
        return None
    try:
        from cryptography.fernet import Fernet

        from django.conf import settings as dj_settings

        return Fernet(dj_settings.FERNET_KEY.encode()).decrypt(bytes(value)).decode()
    except Exception:  # noqa: BLE001
        return None


def _verify_slack_signature(secret: str, timestamp: str, body: bytes, submitted: str) -> bool:
    """Slack signing verification (docs.slack.com authentication): the expected
    signature is `v0=` + HMAC-SHA256(secret, `v0:{timestamp}:{body}`) and must
    match the X-Slack-Signature header exactly (constant-time compare). The
    timestamp must be within ±5 minutes to kill replays."""
    try:
        if abs(utcnow().timestamp() - int(timestamp or 0)) > 300:  # replay protection (±5 min)
            return False
    except ValueError:
        return False
    basestring = f"v0:{timestamp}:{body.decode('utf-8', 'ignore')}"
    expected = "v0=" + hmac_mod.new(secret.encode(), basestring.encode(), hashlib.sha256).hexdigest()
    return hmac_mod.compare_digest(expected, submitted or "")


def _slack_connector_from_request(request) -> McpConnector | None:
    team_id = request.POST.get("team_id") or ""
    connector = McpConnector.objects.filter(slack_team_id=team_id, agent_kind="slack", status="active").first()
    return connector


def _form_to_json(request) -> dict:
    return {k: v for k, v in request.POST.items()}


def _proxy_internal(request, path: str, data: dict | None):
    from django.test import RequestFactory

    factory = RequestFactory()
    method = "POST" if data is not None else "GET"
    kwargs = {"data": jsonlib.dumps(data or {}), "content_type": "application/json"} if method == "POST" else {}
    req = factory.generic(method, path, **kwargs)
    req.META["REMOTE_ADDR"] = request.META.get("REMOTE_ADDR", "")
    # internal trusted dispatch: connector acts with its own token
    req.META["HTTP_AUTHORIZATION"] = f"Bearer {request._connector_raw_token}"  # noqa: SLF001
    req.json = data or {}
    req.expand = []
    req.idempotency_key = None
    return req


@csrf_exempt
def slack_events(request):
    """POST /api/v1/dev/integrations/slack — url verification + slash commands."""
    if request.method != "POST":
        return JsonResponse(error_payload("method_not_allowed"), status=405)
    body = request.body
    form = _form_to_json(request)
    payload = {}
    ctype = (request.headers.get("Content-Type") or "").lower()
    if "application/json" in ctype:
        try:
            payload = jsonlib.loads(body.decode() or "{}")
        except Exception:
            payload = {}
    if payload.get("type") == "url_verification":
        return JsonResponse({"challenge": payload.get("challenge")})

    team_id = form.get("team_id") or payload.get("team", {}).get("id") or ""
    connector = McpConnector.objects.filter(slack_team_id=team_id, agent_kind="slack", status="active").first()
    if not connector:
        return JsonResponse({"response_type": "ephemeral",
                             "text": "This Slack workspace is not connected to an AetherSchedule org."})
    secret = _decrypt(connector.slack_signing_secret_enc)
    if secret:
        # Fail closed: with a signing secret configured, a missing header is a 401.
        ts = request.headers.get("X-Slack-Request-Timestamp", "")
        sig = request.headers.get("X-Slack-Signature", "")
        if not sig or not _verify_slack_signature(secret, ts, body, sig):
            return JsonResponse({"response_type": "ephemeral", "text": "Invalid request signature."}, status=401)

    command = form.get("command") or ""
    text = (form.get("text") or "").strip()
    raw_token = f"{connector.token_prefix}.{_token_secret(connector)}"
    request._connector_raw_token = raw_token  # noqa: SLF001 — internal dispatch only

    from apps.devplatform.api_resources import nl_slots, slots_query, booking_create

    try:
        if command.endswith("aether-slots"):
            parts = text.split()
            et_ref = parts[0] if parts else ""
            et = _resolve_event_type(connector.org_id, et_ref)
            if not et:
                return JsonResponse({"response_type": "ephemeral", "text": "Unknown event type. Try the id from `/aether-types`."})
            when = " ".join(parts[1:]) or "next 3 days"
            req = _proxy_internal(request, "/api/v1/dev/nl-slots",
                                  {"query": when, "event_type_id": str(et.id),
                                   "timezone": connector.org.default_timezone})
            result = nl_slots(req)
            data = jsonlib.loads(result.content)
            slots = (data.get("slots") or [])[:5]
            if not slots:
                return JsonResponse({"response_type": "ephemeral", "text": "No open slots found for that window."})
            lines = [f"*{et.name}* — open slots ({data.get('interpreted', {}).get('timezone', '')})"]
            for s in slots:
                lines.append(f"• `{s.get('start')}`")
            lines.append("\nBook with: `/aether-book " + str(et.id) + " <start-iso> <your-email>`")
            return JsonResponse({"response_type": "in_channel", "text": "\n".join(lines)})

        if command.endswith("aether-book"):
            parts = text.split()
            if len(parts) < 3:
                return JsonResponse({"response_type": "ephemeral",
                                     "text": "Usage: `/aether-book <event_type_id> <start-iso> <email> [name]`"})
            et_id, start, email = parts[0], parts[1], parts[2]
            name = " ".join(parts[3:]) or email.split("@")[0]
            req = _proxy_internal(request, "/api/v1/dev/bookings",
                                  {"event_type_id": et_id, "start": start,
                                   "attendee": {"name": name, "email": email,
                                                "timezone": connector.org.default_timezone}})
            result = booking_create(req)
            data = jsonlib.loads(result.content)
            if result.status_code >= 400:
                err = (data.get("error") or {})
                msg = err.get("message") or "Booking failed."
                if err.get("code") == "confirmation_required":
                    msg = ("Policy: bookings need explicit confirmation. Ask the organizer to approve, "
                           "or run with the confirmation token.")
                return JsonResponse({"response_type": "ephemeral", "text": f":warning: {msg}"})
            return JsonResponse({"response_type": "in_channel",
                                 "text": f":calendar: Booked *{data.get('event_type', {}).get('name', '')}* "
                                         f"at {data.get('starts_at')} for {email} (sandbox: {data.get('sandbox', False)})"})

        return JsonResponse({"response_type": "ephemeral",
                             "text": "Commands: `/aether-slots <event-type> <when>`, `/aether-book <id> <start> <email>`"})
    except Exception as exc:  # noqa: BLE001
        return JsonResponse({"response_type": "ephemeral", "text": f"Error: {str(exc)[:200]}"})


def _token_secret(connector: McpConnector) -> str:
    """The connector token secret is only needed to re-issue internal calls;
    we keep a decryptable copy for Slack-mode connectors (Fernet at rest)."""
    return _decrypt(connector.token_enc) or ""


def _resolve_event_type(org_id: str, ref: str):
    from apps.scheduling.models import EventType

    qs = EventType.objects.filter(org_id=org_id, deleted_at__isnull=True, status="active")
    return qs.filter(id=ref).first() or qs.filter(slug=ref).first() or qs.filter(name__iexact=ref).first()


# ----------------------------------------------------------------------------------
# widget config for publishable keys (feature 99)
# ----------------------------------------------------------------------------------


@csrf_exempt
def widget_config(request):
    """GET /api/v1/dev/widget/config — publishable-key embed configuration."""
    if request.method != "GET":
        return JsonResponse(error_payload("method_not_allowed"), status=405)
    try:
        ctx = resolve_dev_context(request)
    except DevAuthError as exc:
        return JsonResponse(exc.payload, status=errors_status(exc))
    if ctx.actor != "publishable":
        return JsonResponse(error_payload("key_mode_mismatch",
                                          "Use a publishable key (pk_live_/pk_test_) for widget config."),
                            status=401)
    from apps.scheduling.models import EventType

    org = ctx.org
    event_types = list(EventType.objects.filter(org=org, deleted_at__isnull=True,
                                                status="active", visibility="public")
                       .values("id", "name", "slug", "duration_minutes", "color", "price_cents", "currency"))
    for et in event_types:
        et["id"] = str(et["id"])
    return JsonResponse({
        "org": {"name": org.name, "slug": org.slug, "logo": org.logo,
                "primary_color": org.primary_color, "secondary_color": org.secondary_color,
                "default_timezone": org.default_timezone, "default_locale": org.default_locale},
        "mode": ctx.mode,
        "event_types": event_types,
        "booking_base": f"/book/{org.slug}",
        "embed": {"script": "/static/widget.js",
                  "usage": '<script src="https://your-domain/static/widget.js" data-aether-org="' + org.slug + '" defer></script>'},
    })


def errors_status(exc: DevAuthError) -> int:
    from apps.devplatform.errors import http_for

    return http_for(exc.code)
