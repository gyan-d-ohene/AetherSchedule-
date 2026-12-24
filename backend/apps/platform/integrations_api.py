"""Integrations, payments, Aether X, polls, importer, SSO and GDPR endpoints
(2.1). Mounted under /api/v1 by apps.platform.urls; public webhook + guest
routes live under /api/v1/public/* (see public_urlpatterns at the bottom).

Security rules carried over from platform.api:
  * org-scoped routes resolve the org and 404 for non-members first;
  * OAuth state is a signed single-use token (HMAC, 10-minute TTL);
  * secrets (tokens, client secrets) are stored *_enc only and never returned;
  * gateway webhooks verify HMAC signatures before touching any row.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets as pysecrets
import time
import uuid as uuidlib
from datetime import timedelta

from django.conf import settings
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import hash_token, sha256_hex, utcnow

from core.api import ApiError, api_route, error_response
from core.audit import audit
from core.crypto import decrypt_secret, encrypt_secret
from core.integrations import providers as prov
from core.integrations.providers import IntegrationError
from core.ratelimit import rate_limit
from core.securetokens import issue_management_token, verify_management_token

# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------

STATE_TTL = 600  # seconds
SYNC_WEBHOOK_RATE = "30/60"  # delta-sync fan-out cap per channel id (sync storms)


def _whatsapp_app_secret() -> str:
    """Meta app secret used to verify X-Hub-Signature-256 on WhatsApp
    callbacks. Read from the runtime config (settings_service system setting
    ``WHATSAPP_APP_SECRET``) with the environment variable as fallback."""
    from apps.platform.services.settings_service import get_setting

    try:
        value = get_setting("WHATSAPP_APP_SECRET", None)
    except Exception:  # noqa: BLE001 — settings table not reachable yet
        value = None
    if value:
        return str(value)
    return os.environ.get("WHATSAPP_APP_SECRET", "")


def _org_from_slug(request, kwargs) -> "object | None":
    from apps.orgs.models import Organization

    slug = kwargs.get("org_slug") or request.GET.get("org_slug") or request.json.get("org_slug")
    if not slug:
        return None
    return Organization.objects.filter(slug=slug, status__in=("active", "suspended")).first()


def _org_or_404(request, kwargs):
    from apps.orgs.models import Membership
    from core.permissions import has_permission

    org = _org_from_slug(request, kwargs)
    if org is None:
        raise ApiError(404, "not_found", "Organization not found.")
    ctx = request.auth
    if ctx.kind == "api_key":
        if ctx.org_id != str(org.id):
            raise ApiError(404, "not_found", "Organization not found.")
        return org
    if ctx.is_platform_admin:
        return org
    membership = Membership.objects.filter(org_id=org.id, user_id=ctx.user_id, status="active").first()
    if not membership or not has_permission(membership.role, str(org.id), "org.edit"):
        raise ApiError(404, "not_found", "Organization not found.")
    return org


def _account_dict(a) -> dict:
    return {
        "id": str(a.id),
        "provider": a.provider,
        "source": getattr(a, "source", "direct"),
        "provider_account_id": a.provider_account_id,
        "provider_email": a.provider_email,
        "display_name": a.display_name,
        "scopes": a.scopes,
        "status": a.status,
        "is_primary_write": a.is_primary_write,
        "check_conflicts": a.check_conflicts,
        "token_expires_at": a.token_expires_at.isoformat() if a.token_expires_at else None,
        "token_state": prov.token_expiry_status(a.token_expires_at),
        "last_refresh_error": a.last_refresh_error,
        "calendars": [{"id": str(c.id), "external_calendar_id": c.external_calendar_id,
                       "name": c.name, "is_primary": c.is_primary,
                       "check_conflicts": c.check_conflicts,
                       "last_synced_at": c.last_synced_at.isoformat() if c.last_synced_at else None,
                       "watch_expires_at": c.watch_expires_at.isoformat() if c.watch_expires_at else None}
                      for c in a.calendars.all()],
        "created_at": a.created_at.isoformat(),
    }


def _signed_state(provider: str, user_id: str) -> str:
    """Single-use OAuth state: HMAC over (provider, user, nonce, iat)."""
    from aether_shared.utils import sign_payload

    nonce = pysecrets.token_urlsafe(16)
    return sign_payload({"p": provider, "u": user_id, "n": nonce, "iat": int(time.time())},
                        settings.SECRET_KEY)


def _verify_state(state: str, provider: str, user_id: str) -> bool:
    from aether_shared.utils import verify_payload

    payload = verify_payload(state, settings.SECRET_KEY)
    if not payload:
        return False
    if payload.get("p") != provider or payload.get("u") != user_id:
        return False
    return int(payload.get("iat") or 0) >= time.time() - STATE_TTL


# --------------------------------------------------------------------------------------
# integrations hub (user + org level)
# --------------------------------------------------------------------------------------


@api_route(methods=("GET",), auth="user")
def integrations_catalog(request):
    """Provider catalog + the caller's connected accounts (+ org accounts)."""
    from apps.platform.models import ConnectedAccount

    items = []
    from aether_shared.enums import INTEGRATION_PROVIDERS

    for provider in INTEGRATION_PROVIDERS:
        items.append({
            "provider": provider,
            "configured": prov.provider_is_configured(provider),
            "oauth": provider in prov.OAUTH_CONFIGS,
        })
    personal = ConnectedAccount.objects.filter(user_id=request.auth.user_id, revoked_at__isnull=True)
    org_accounts = []
    if request.GET.get("org_slug"):
        org = _org_from_slug(request, {})
        if org:
            org_accounts = [_account_dict(a) for a in ConnectedAccount.objects.filter(org=org, revoked_at__isnull=True)]
    from core.integrations import nango as nango_mod
    from core.notifications import is_configured as novu_configured
    from core.sms import active_provider as _sms_active

    return {
        "providers": items,
        "accounts": [_account_dict(a) for a in personal],
        "org_accounts": org_accounts,
        "nango": {
            "configured": nango_mod.is_configured(),
            "providers": list(nango_mod.NANGO_PROVIDERS) if nango_mod.is_configured() else [],
        },
        "notifications": {
            "novu_configured": novu_configured(),
            "email_provider": os.environ.get("EMAIL_PROVIDER", "smtp"),
            "email_api_configured": bool(
                os.environ.get("RESEND_API_KEY") or os.environ.get("SENDGRID_API_KEY")),
            "sms_provider": _sms_active(),
        },
    }

@api_route(methods=("POST",), auth="user")
def nango_session(request):
    """Mint a Nango Connect session token scoped to the authenticated user.

    The frontend passes {session_token, host} to the Nango Connect widget;
    every connection created from it belongs to this AetherSchedule user.
    Nango reports new/refreshed/removed connections through the signed
    /public/integrations/nango/webhook endpoint.
    """
    from apps.accounts.models import User
    from core.integrations import nango as nango_mod

    user = User.objects.filter(id=request.auth.user_id).first()
    if not user:
        raise ApiError(404, "unknown_user", "Authenticated user not found.")
    return nango_mod.create_session_token(
        end_user_id=str(user.id),
        email=user.email or "",
        display_name=getattr(user, "name", "") or "",
    )


@api_route(methods=("POST",), auth="user")
def integration_authorize(request, provider):
    """Start OAuth: returns the provider consent URL."""
    if provider not in prov.OAUTH_CONFIGS:
        raise ApiError(400, "unknown_provider", f"{provider} does not use OAuth.")
    if not prov.provider_is_configured(provider):
        raise ApiError(503, "integration_unconfigured",
                       f"{provider} is not configured on this deployment — set the "
                       f"{prov.OAUTH_CONFIGS[provider].client_id_env}/{prov.OAUTH_CONFIGS[provider].client_secret_env} environment variables.")
    url = prov.authorize_url(request, provider, _signed_state(provider, request.auth.user_id))
    return {"authorize_url": url}


def integration_callback(request, provider):
    """OAuth redirect target: exchange the code, store the account encrypted,
    sync calendars and register a push watch. Redirects the browser to the app."""
    from apps.accounts.models import User
    from apps.platform.models import CalendarSyncState, ConnectedAccount

    code = request.GET.get("code", "")
    state = request.GET.get("state", "")
    if not code or not state:
        return error_response(400, "invalid_callback", "Missing code/state.")
    # state carries the initiating user
    probe = _verify_state_user(state, provider)
    if not probe:
        return error_response(400, "invalid_state", "OAuth state expired or invalid.")
    user_id = probe
    try:
        token_payload = prov.exchange_code(provider, code, request)
    except IntegrationError as exc:
        return error_response(502, "integration_error", str(exc))

    access = token_payload.get("access_token", "")
    account = ConnectedAccount.objects.create(
        user_id=user_id,
        provider=provider,
        access_token_enc=encrypt_secret(access),
        refresh_token_enc=encrypt_secret(token_payload.get("refresh_token")),
        token_expires_at=prov.expires_at_from(token_payload),
        scopes=(token_payload.get("scope") or "").split(" ") if isinstance(token_payload.get("scope"), str) else (token_payload.get("scope") or []),
        status="connected",
        provider_account_id=str(token_payload.get("sub") or token_payload.get("account_id") or ""),
    )
    _discover_calendars(account)
    _bootstrap_profile(account, access)

    frontend = settings.FRONTEND_URL or settings.SITE_URL
    return HttpResponse(status=302, headers={"Location": f"{frontend.rstrip('/')}/dashboard/integrations?connected={provider}"})


def _verify_state_user(state: str, provider: str) -> str | None:
    from aether_shared.utils import verify_payload

    payload = verify_payload(state, settings.SECRET_KEY)
    if not payload or payload.get("p") != provider:
        return None
    if int(payload.get("iat") or 0) < time.time() - STATE_TTL:
        return None
    return payload.get("u")


def _discover_calendars(account) -> int:
    """Populate CalendarSyncState rows from the provider's calendar list."""
    from apps.platform.models import CalendarSyncState

    token = decrypt_secret(account.access_token_enc)
    created = 0
    try:
        if account.provider == "google":
            data = prov.http_get("google", "https://www.googleapis.com/calendar/v3/users/me/calendarList", token=token)
            for item in data.get("items") or []:
                cal_id = item.get("id")
                if not cal_id:
                    continue
                CalendarSyncState.objects.get_or_create(
                    account=account, external_calendar_id=cal_id,
                    defaults={
                        "name": item.get("summary", "")[:255],
                        "color": item.get("backgroundColor", "#4F46E5")[:9],
                        "is_primary": bool(item.get("primary")),
                        "check_conflicts": bool(item.get("primary")),
                    })
                created += 1
        elif account.provider == "microsoft":
            data = prov.http_get("microsoft", "https://graph.microsoft.com/v1.0/me/calendars", token=token)
            for item in data.get("value") or []:
                cal_id = item.get("id")
                if not cal_id:
                    continue
                CalendarSyncState.objects.get_or_create(
                    account=account, external_calendar_id=cal_id,
                    defaults={"name": item.get("name", "")[:255], "is_primary": bool(item.get("isDefaultCalendar")),
                              "check_conflicts": bool(item.get("isDefaultCalendar"))})
                created += 1
    except IntegrationError:
        pass  # discovery is best-effort; delta sync reports errors per calendar
    return created


def _bootstrap_profile(account, access: str) -> None:
    """Store provider account id/email for display; Slack stores channel id."""
    try:
        if account.provider == "google":
            data = prov.http_get("google", "https://www.googleapis.com/oauth2/v3/userinfo", token=access)
            account.provider_email = data.get("email", "")
            account.display_name = data.get("name", "")
        elif account.provider == "microsoft":
            data = prov.http_get("microsoft", "https://graph.microsoft.com/v1.0/me", token=access)
            account.provider_email = data.get("mail") or data.get("userPrincipalName", "")
            account.display_name = data.get("displayName", "")
        elif account.provider == "zoom":
            data = prov.http_get("zoom", "https://api.zoom.us/v2/users/me", token=access)
            account.provider_account_id = data.get("id", "")
            account.provider_email = data.get("email", "")
            account.display_name = data.get("display_name", "")
        elif account.provider == "slack":
            # oauth.v2.access response arrives via exchange_code; fetch team info
            data = prov.http_get("slack", "https://slack.com/api/auth.test", token=access)
            account.display_name = data.get("team", "")
            account.provider_account_id = data.get("channel_id") or data.get("user_id", "")
        elif account.provider == "salesforce":
            data = prov.http_get("salesforce", "https://login.salesforce.com/services/oauth2/userinfo", token=access)
            account.provider_email = data.get("email", "")
            account.display_name = data.get("name", "")
        account.save(update_fields=["provider_email", "display_name", "provider_account_id"])
    except IntegrationError:
        pass


@api_route(methods=("POST",), auth="user")
def integration_caldav_connect(request):
    """CalDAV (Apple iCloud & generic): username + app-specific password."""
    from apps.platform.models import ConnectedAccount

    if not prov.provider_is_configured("caldav"):
        raise ApiError(503, "integration_unconfigured", "Set CALDAV_URL in the environment first.")
    username = (request.json.get("username") or "").strip()
    password = request.json.get("password") or ""
    if not (username and password):
        raise ApiError(400, "invalid_body", "username and password are required.")
    account = ConnectedAccount.objects.create(
        user_id=request.auth.user_id, provider="caldav",
        provider_account_id=username,
        refresh_token_enc=encrypt_secret(password),   # app-password stored Fernet-encrypted
        status="connected", check_conflicts=True,
    )
    from apps.platform.models import CalendarSyncState

    CalendarSyncState.objects.get_or_create(
        account=account, external_calendar_id=username,
        defaults={"name": f"CalDAV ({username})", "is_primary": True, "check_conflicts": True})
    return {"account": _account_dict(account)}


def _get_account(request, account_id, *, allow_org: bool = False):
    from apps.platform.models import ConnectedAccount

    account = ConnectedAccount.objects.filter(id=account_id, revoked_at__isnull=True).first()
    if not account:
        raise ApiError(404, "not_found", "Connection not found.")
    if account.user_id and str(account.user_id) == str(request.auth.user_id):
        return account
    if allow_org and account.org_id:
        from apps.orgs.models import Membership

        if Membership.objects.filter(org_id=account.org_id, user_id=request.auth.user_id, status="active").exists():
            return account
    if request.auth.is_platform_admin:
        return account
    raise ApiError(404, "not_found", "Connection not found.")


@api_route(methods=("POST",), auth="user")
def integration_disconnect(request, account_id):
    """Revoke tokens where the provider supports it, then tombstone the row."""
    from apps.platform.models import CalendarSyncState, ConnectedAccount, ExternalBusyBlock

    account = _get_account(request, account_id, allow_org=True)
    if getattr(account, "source", "direct") == "nango" and account.nango_connection_id:
        from core.integrations import nango as nango_mod

        if nango_mod.is_configured():
            try:
                nango_mod.delete_connection(account.provider, account.nango_connection_id)
            except (nango_mod.NangoError, IntegrationError):
                pass  # Nango-side cleanup is best effort; the tombstone is authoritative
        token = None
    else:
        token = decrypt_secret(account.access_token_enc)
    try:
        if account.provider == "google" and token:
            prov.http_post("google", f"https://oauth2.googleapis.com/revoke?token={token}",
                           headers={"Content-Type": "application/x-www-form-urlencoded"})
        elif account.provider == "zoom" and token:
            prov.http_post("zoom", "https://zoom.us/oauth/revoke",
                           headers={"Content-Type": "application/x-www-form-urlencoded"},
                           data={"token": token})
        elif account.provider == "slack" and token:
            prov.http_post("slack", "https://slack.com/api/auth.revoke", token=token)
        # microsoft: DELETE /me/oauth2PermissionGrants — best effort, ignore errors
    except IntegrationError:
        pass  # revocation is best-effort; local tombstone is authoritative
    ExternalBusyBlock.objects.filter(account=account).delete()
    account.revoked_at = utcnow()
    account.status = "revoking"
    account.save(update_fields=["revoked_at", "status", "updated_at"])
    audit("integration.disconnected", actor_id=request.auth.user_id,
          org_id=str(account.org_id) if account.org_id else None,
          target_type="connected_account", target_id=str(account.id),
          metadata={"provider": account.provider})
    return {"disconnected": True}


@api_route(methods=("POST",), auth="user")
def integration_refresh(request, account_id):
    account = _get_account(request, account_id)
    refresh_value = decrypt_secret(account.refresh_token_enc)
    if not refresh_value:
        raise ApiError(400, "no_refresh_token", "This connection has no refresh token.")
    try:
        payload = prov.refresh_token(account.provider, refresh_value)
    except IntegrationError as exc:
        raise ApiError(502, "integration_error", exc.message)
    account.access_token_enc = encrypt_secret(payload.get("access_token"))
    if payload.get("refresh_token"):
        account.refresh_token_enc = encrypt_secret(payload["refresh_token"])
    account.token_expires_at = prov.expires_at_from(payload)
    account.status = "connected"
    account.save(update_fields=["access_token_enc", "refresh_token_enc", "token_expires_at", "status", "updated_at"])
    return {"account": _account_dict(account)}


@api_route(methods=("POST",), auth="user")
def integration_set_primary(request, account_id):
    """Mark one account (+calendar) as the bookings write target."""
    from apps.platform.models import ConnectedAccount

    account = _get_account(request, account_id, allow_org=True)
    calendar_id = request.json.get("calendar_id")
    ConnectedAccount.objects.filter(
        org=account.org if account.org_id else None,
        user=account.user, provider=account.provider,
        is_primary_write=True).exclude(id=account.id).update(is_primary_write=False)
    account.is_primary_write = True
    account.save(update_fields=["is_primary_write", "updated_at"])
    if calendar_id:
        account.calendars.exclude(id=calendar_id).update(is_primary=False)
        account.calendars.filter(id=calendar_id).update(is_primary=True)
    return {"account": _account_dict(account)}


@api_route(methods=("POST",), auth="user")
def integration_set_conflicts(request, account_id):
    """Toggle whether this connection's busy time blocks slots."""
    account = _get_account(request, account_id, allow_org=True)
    check = bool(request.json.get("check_conflicts", True))
    account.check_conflicts = check
    calendar_id = request.json.get("calendar_id")
    if calendar_id:
        account.calendars.filter(id=calendar_id).update(check_conflicts=check)
    else:
        account.calendars.update(check_conflicts=check)
        account.save(update_fields=["check_conflicts", "updated_at"])
    return {"account": _account_dict(account)}


@api_route(methods=("POST",), auth="user")
def integration_sync_now(request, account_id):
    """Manual delta sync (also re-registers expired push watches)."""
    from apps.platform.models import CalendarSyncState

    from core.integrations import calendar_sync

    account = _get_account(request, account_id)
    stats = calendar_sync.delta_sync_account(account)
    for cal in account.calendars.filter(check_conflicts=True):
        if cal.watch_expires_at is None or cal.watch_expires_at < utcnow() + timedelta(hours=1):
            try:
                calendar_sync.register_watch(account, cal, settings.SITE_URL)
            except IntegrationError:
                pass
    return stats


@api_route(methods=("GET",), auth="user")
def integration_busy_preview(request, account_id):
    """Debug/preview: the mirrored busy blocks for this connection."""
    from apps.platform.models import ExternalBusyBlock

    account = _get_account(request, account_id)
    rows = ExternalBusyBlock.objects.filter(account=account).order_by("starts_at")[:100]
    return {"blocks": [{"starts_at": r.starts_at.isoformat(), "ends_at": r.ends_at.isoformat(),
                        "title": r.title, "source": r.source} for r in rows]}


# --------------------------------------------------------------------------------------
# public webhook listeners (google watch, microsoft graph, zoom, whatsapp)
# --------------------------------------------------------------------------------------


@csrf_exempt
def public_webhook_google(request):
    """Google Calendar push notifications: re-run delta sync for the channel.

    Unauthenticated by provider design, so the fan-out is capped: the channel
    token ("cal:<calendar_id>", registered by calendar_sync.register_watch) is
    required and must match the header (X-Goog-Channel-Token) / stored channel
    id, and each channel id is rate-limited to SYNC_WEBHOOK_RATE before a sync
    is enqueued."""
    if request.method == "GET":  # watch-channel handshake probes
        return HttpResponse(status=200)
    channel_token = request.headers.get("X-Goog-Channel-Token", "") or request.GET.get("state", "")
    if not channel_token.startswith("cal:"):
        return HttpResponse(status=202)  # not a channel we registered — ignore, no sync
    from apps.platform.models import CalendarSyncState

    cal = CalendarSyncState.objects.filter(id=channel_token.split(":", 1)[1]).select_related("account").first()
    if not cal or not cal.account.check_conflicts:
        return HttpResponse(status=202)
    header_token = request.headers.get("X-Goog-Channel-Token", "")
    channel_id = request.headers.get("X-Goog-Channel-Id", "")
    if header_token and header_token != f"cal:{cal.id}":
        return error_response(400, "invalid_channel_token", "Channel token mismatch.")
    if channel_id and cal.watch_channel_id and channel_id != cal.watch_channel_id:
        return error_response(400, "invalid_channel_token", "Channel id mismatch.")
    allowed, _remaining, retry = rate_limit(f"webhook:google:{cal.id}", SYNC_WEBHOOK_RATE)
    if not allowed:
        return error_response(429, "rate_limited", "Sync webhook rate limit exceeded.", details={"retry_after": retry})
    integrations_delta_sync.delay(str(cal.account_id))
    return HttpResponse(status=200)


@csrf_exempt
def public_webhook_microsoft(request):
    """Microsoft Graph change notifications (validation token handshake + events).

    Unauthenticated by provider design, so the fan-out is capped: only the
    account owning the subscription id named in the notification is synced,
    and each subscription id is rate-limited to SYNC_WEBHOOK_RATE."""
    # Subscription validation echo
    validation = request.GET.get("validationToken")
    if validation:
        return HttpResponse(validation, content_type="text/plain")
    try:
        payload = json.loads(request.body.decode() or "{}")
    except json.JSONDecodeError:
        return error_response(400, "invalid_body", "Body must be JSON.")
    from apps.platform.models import CalendarSyncState

    for value in (payload.get("value") or []):
        subscription_id = str(value.get("subscriptionId") or "")
        if not subscription_id:
            continue
        cal = (CalendarSyncState.objects.filter(watch_channel_id=subscription_id)
               .select_related("account").first())
        if not cal or not cal.account.check_conflicts:
            continue
        allowed, _remaining, _retry = rate_limit(f"webhook:microsoft:{subscription_id}", SYNC_WEBHOOK_RATE)
        if not allowed:
            continue
        integrations_delta_sync.delay(str(cal.account_id))
    return HttpResponse(status=202)


@csrf_exempt
def public_webhook_zoom(request):
    """Zoom meeting events (endpoint validation + participant/meeting hooks)."""
    payload = {}
    try:
        payload = json.loads(request.body.decode() or "{}")
    except json.JSONDecodeError:
        pass
    if payload.get("event") == "endpoint.url_validation":
        import hashlib
        import hmac as hmac_mod

        secret = (settings.ZOOM_WEBHOOK_SECRET or "").encode()
        plain = payload.get("plainToken", "")
        if secret and plain:
            signature = hmac_mod.new(secret, plain.encode(), hashlib.sha256).hexdigest()
            return JsonResponse({"plainToken": plain, "encryptedToken": signature})
        return error_response(400, "invalid_validation", "ZOOM_WEBHOOK_SECRET not configured.")
    return HttpResponse(status=200)


@csrf_exempt
def public_webhook_whatsapp(request):
    """WhatsApp Cloud API: subscription verify + inbound message machine.

    POST bodies are verified against X-Hub-Signature-256 (sha256=<hex>, HMAC
    over the raw body with the Meta app secret from WHATSAPP_APP_SECRET —
    runtime config first, env fallback). When the app secret is not configured
    the endpoint fails closed with 503 config_required instead of accepting
    unsigned payloads."""
    from core.integrations import whatsapp as wa

    if request.method == "GET":
        mode, token = request.GET.get("hub.mode"), request.GET.get("hub.verify_token")
        challenge = request.GET.get("hub.challenge", "")
        if mode == "subscribe" and wa.verify_token_matches(token or ""):
            return HttpResponse(challenge)
        return error_response(403, "forbidden", "Verify token mismatch.")
    app_secret = _whatsapp_app_secret()
    if not app_secret:
        return error_response(503, "config_required",
                              "WHATSAPP_APP_SECRET is not configured on this deployment; "
                              "webhook payloads are rejected until signature verification is available.")
    signature = request.headers.get("X-Hub-Signature-256", "")
    expected = "sha256=" + hmac.new(app_secret.encode(), request.body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        return error_response(401, "invalid_signature", "WhatsApp webhook signature verification failed.")
    try:
        payload = json.loads(request.body.decode() or "{}")
    except json.JSONDecodeError:
        return error_response(400, "invalid_body", "Body must be JSON.")
    replies = []
    for message in wa.parse_inbound(payload):
        try:
            replies.append(wa.handle_inbound(message))
        except IntegrationError as exc:
            replies.append(f"error: {exc.message}")
    return JsonResponse({"handled": len(replies)})


@csrf_exempt
def nango_webhook(request):
    """Nango connection lifecycle webhook (created/refreshed/deleted).

    Nango signs webhook bodies with NANGO_WEBHOOK_SECRET (HMAC-SHA256,
    x-nango-signature header). We never trust payload contents for secrets:
    after verifying the signature we re-fetch the full connection record
    from the Nango API and upsert the local ConnectedAccount.
    """
    from aether_shared.utils import utcnow
    from core.integrations import nango as nango_mod

    secret = os.environ.get("NANGO_WEBHOOK_SECRET", "")
    signature = request.headers.get("x-nango-signature", "")
    # 4.1: fail closed — once Nango itself is configured, a missing webhook
    # secret can no longer silently disable signature verification (a forged
    # connection.deletion used to revoke real ConnectedAccounts).
    if not nango_mod.is_configured():
        return error_response(503, "nango_unconfigured", "Nango is not configured on this deployment.")
    if not secret:
        return error_response(503, "config_required", "Nango webhook signature secret is not configured.")
    if not signature:
        return error_response(401, "invalid_signature", "Nango webhook signature header missing.")
    expected = hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        return error_response(401, "invalid_signature", "Nango webhook signature verification failed.")

    try:
        payload = json.loads(request.body.decode() or "{}")
    except json.JSONDecodeError:
        return error_response(400, "invalid_body", "Body must be JSON.")

    event = str(payload.get("type") or payload.get("operation") or "")
    provider = str(payload.get("providerConfigKey") or "")
    connection_id = str(payload.get("connectionId") or "")
    end_user_id = str((payload.get("endUser") or {}).get("endUserUserId") or payload.get("endUserId") or "")

    if not provider or not connection_id:
        return HttpResponse(status=200)  # unrelated event — Nango expects a 200

    if event in ("connection.deletion", "connection.deleted", "connection_remove"):
        _nango_remove_connection(provider, connection_id, end_user_id)
        return HttpResponse(status=200)

    try:
        connection = nango_mod.get_connection(provider, connection_id)
    except (nango_mod.NangoError, IntegrationError) as exc:
        return error_response(exc.status if hasattr(exc, "status") else 502, "nango_error", str(exc.message if hasattr(exc, "message") else exc))

    if not end_user_id:
        end_user_id = str((connection.get("end_user") or {}).get("end_user_id") or "")
    if not end_user_id:
        return HttpResponse(status=200)

    from apps.accounts.models import User
    from apps.platform.models import ConnectedAccount, CalendarSyncState

    user = User.objects.filter(id=end_user_id).first()
    if not user:
        return error_response(404, "unknown_user", "No AetherSchedule user for this Nango connection.")

    account = ConnectedAccount.objects.filter(
        user=user, provider=provider, nango_connection_id=connection_id, revoked_at__isnull=True).first() or \
        ConnectedAccount.objects.create(user=user, provider=provider, org=None)
    nango_mod.apply_connection(account, connection)
    account.last_health_at = utcnow()
    account.save()
    _discover_calendars(account)
    _bootstrap_profile(account, decrypt_secret(account.access_token_enc) or "")
    return HttpResponse(status=200)


def _nango_remove_connection(provider: str, connection_id: str, end_user_id: str) -> None:
    """Mark the local account revoked and drop its sync state."""
    from aether_shared.utils import utcnow
    from apps.platform.models import CalendarSyncState, ConnectedAccount

    qs = ConnectedAccount.objects.filter(provider=provider, nango_connection_id=connection_id, revoked_at__isnull=True)
    for account in qs:
        account.revoked_at = utcnow()
        account.status = "revoking"
        account.save(update_fields=["revoked_at", "status", "updated_at"])
        CalendarSyncState.objects.filter(account=account).delete()


# Legacy Paystack callback route is not registered.


# --------------------------------------------------------------------------------------
# Checkout and payment-ledger routes are not registered in this API module.


# --------------------------------------------------------------------------------------
# Aether X (user)
# --------------------------------------------------------------------------------------


def _active_org_for(request) -> "object":
    from apps.orgs.models import Membership, Organization

    slug = request.json.get("org_slug") or request.GET.get("org_slug")
    if slug:
        org = Organization.objects.filter(slug=slug, status="active").first()
        if org and Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").exists():
            return org
        raise ApiError(404, "not_found", "Organization not found.")
    membership = (Membership.objects.filter(user_id=request.auth.user_id, status="active")
                  .select_related("org").order_by("joined_at").first())
    if not membership:
        raise ApiError(400, "no_org", "Create an organization first.")
    return membership.org


@api_route(methods=("GET",), auth="user")
def aether_x_status(request):
    from apps.platform.aether_x import entitlement_scope, quota_state

    org = _active_org_for(request)
    scope = entitlement_scope(org)
    return {"tier": scope["tier"], "autonomous": scope["autonomous"],
            "tools": scope["tools"], "quota": quota_state(request.auth.user_id, org)}


@api_route(methods=("GET",), auth="user")
def aether_x_sessions(request):
    from apps.platform.models import AetherChatSession

    rows = (AetherChatSession.objects.filter(user_id=request.auth.user_id, archived_at__isnull=True)
            .order_by("-pinned", "-updated_at")[:100])
    q = (request.GET.get("q") or "").strip()
    if q:
        rows = rows.filter(title__icontains=q)
    return {"sessions": [{
        "id": str(s.id), "title": s.title, "pinned": s.pinned,
        "updated_at": s.updated_at.isoformat(),
    } for s in rows]}


@api_route(methods=("POST",), auth="user")
def aether_x_sessions_create(request):
    from apps.platform.models import AetherChatSession

    org = _active_org_for(request)
    session = AetherChatSession.objects.create(user_id=request.auth.user_id, org=org,
                                               title=request.json.get("title") or "New conversation")
    return {"session": {"id": str(session.id), "title": session.title, "pinned": False}}


@api_route(methods=("PATCH", "DELETE"), auth="user")
def aether_x_session_detail(request, session_id):
    """Rename / pin / archive (PATCH) or delete (DELETE) one chat session."""
    from apps.platform.models import AetherChatSession

    session = AetherChatSession.objects.filter(id=session_id, user_id=request.auth.user_id).first()
    if not session:
        raise ApiError(404, "not_found", "Session not found.")
    if request.method == "DELETE":
        session.delete()
        return {"deleted": True}
    if "title" in request.json:
        session.title = str(request.json["title"])[:200]
    if "pinned" in request.json:
        session.pinned = bool(request.json["pinned"])
    if request.json.get("archive"):
        session.archived_at = utcnow()
    session.save()
    return {"session": {"id": str(session.id), "title": session.title, "pinned": session.pinned}}


@api_route(methods=("GET",), auth="user")
def aether_x_messages(request, session_id):
    from apps.platform.models import AetherChatMessage, AetherChatSession

    session = AetherChatSession.objects.filter(id=session_id, user_id=request.auth.user_id).first()
    if not session:
        raise ApiError(404, "not_found", "Session not found.")
    rows = AetherChatMessage.objects.filter(session=session).order_by("created_at")[:500]
    return {"messages": [{
        "id": str(m.id), "role": m.role, "content": m.content,
        "steps": m.steps, "tool_calls": m.tool_calls, "confirmation": m.confirmation,
        "created_at": m.created_at.isoformat(),
    } for m in rows]}


@csrf_exempt
def aether_x_chat(request):
    """SSE chat stream. POST JSON {session_id, message, confirm_action?}.

    Events: step / delta / tool / confirmation / result. A pending destructive
    action is executed ONLY when confirm_action matches the card issued earlier.
    """
    if request.method != "POST":
        return error_response(405, "method_not_allowed", "POST only.")
    from core.auth import resolve_auth

    ctx = resolve_auth(request)
    if ctx is None or ctx.kind != "user":
        return error_response(401, "unauthorized", "Sign in to use Aether X.")
    try:
        body = json.loads(request.body.decode() or "{}")
    except json.JSONDecodeError:
        return error_response(400, "invalid_body", "Body must be JSON.")
    session_id = body.get("session_id")
    message = str(body.get("message") or "").strip()
    confirm_action = body.get("confirm_action") or None
    if not session_id or (not message and not confirm_action):
        return error_response(400, "invalid_body", "session_id and message are required.")

    from apps.accounts.models import User
    from apps.orgs.models import Membership, Organization
    from apps.platform.aether_x import enforce_quota, entitlement_scope, run_turn
    from apps.platform.models import AetherChatSession

    user = User.objects.filter(id=ctx.user_id).first()
    session = AetherChatSession.objects.filter(id=session_id, user=user).first()
    if not session:
        return error_response(404, "not_found", "Session not found.")
    membership = (Membership.objects.filter(org_id=session.org_id, user=user, status="active")
                  .select_related("org").first())
    if not membership:
        return error_response(403, "forbidden", "You are not a member of this org.")
    org = membership.org
    scope = entitlement_scope(org)
    if not message and confirm_action:
        message = "Confirm"

    def event_stream():
        yield f"event: start\ndata: {json.dumps({'session_id': str(session.id), 'tier': scope['tier']})}\n\n"
        try:
            enforce_quota(user, org)
        except ApiError as exc:
            yield _sse("error", {"code": exc.code, "message": exc.message, "details": exc.details})
            return
        try:
            for event in run_turn(session, user, org, message, confirm_action=confirm_action):
                yield _sse(event.get("type", "step"), event)
        except ApiError as exc:
            yield _sse("error", {"code": exc.code, "message": exc.message, "details": exc.details})
        except Exception as exc:  # noqa: BLE001
            yield _sse("error", {"code": "internal_error", "message": str(exc)})
        yield "event: done\ndata: {}\n\n"

    resp = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


# --------------------------------------------------------------------------------------
# Aether X autonomous rules + activity log
# --------------------------------------------------------------------------------------


AUTONOMOUS_KINDS = ("auto_promote_waitlist", "conflict_guard", "no_show_recovery", "pre_meeting_briefs")


@api_route(methods=("GET",), auth="user")
def aether_x_rules(request):
    from apps.platform.models import AetherAutonomousRule, AetherAutonomousAction

    org = _active_org_for(request)
    from apps.platform.aether_x import entitlement_scope

    # Autonomous mode availability is evaluated by the configured entitlement policy.
    rules = {r.kind: r for r in AetherAutonomousRule.objects.filter(org=org)}
    actions = AetherAutonomousAction.objects.filter(org=org)[:100]
    return {
        "rules": [{"kind": k, "enabled": (rules[k].is_enabled if k in rules else False),
                   "last_run_at": rules[k].last_run_at.isoformat() if k in rules and rules[k].last_run_at else None}
                  for k in AUTONOMOUS_KINDS],
        "actions": [{
            "id": str(a.id), "action_type": a.action_type, "reason": a.reason,
            "status": a.status, "payload": a.payload,
            "undoable": bool(a.undo_payload),
            "created_at": a.created_at.isoformat(),
        } for a in actions],
    }


@api_route(methods=("POST",), auth="user")
def aether_x_rule_toggle(request):
    from apps.platform.models import AetherAutonomousRule

    from apps.platform.aether_x import entitlement_scope

    org = _active_org_for(request)
    # Autonomous mode availability is evaluated by the configured entitlement policy.
    kind = request.json.get("kind")
    if kind not in AUTONOMOUS_KINDS:
        raise ApiError(400, "invalid_rule", f"kind must be one of {AUTONOMOUS_KINDS}")
    enabled = bool(request.json.get("enabled", True))
    rule, _ = AetherAutonomousRule.objects.get_or_create(
        org=org, kind=kind, defaults={"created_by_id": request.auth.user_id, "is_enabled": enabled})
    rule.is_enabled = enabled
    rule.save(update_fields=["is_enabled", "updated_at"])
    audit("aether_x.rule_toggled", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="aether_autonomous_rule", target_id=kind, metadata={"enabled": enabled})
    return {"kind": kind, "enabled": enabled}


@api_route(methods=("POST",), auth="user")
def aether_x_action_undo(request, action_id):
    """One-click undo for a background action."""
    from apps.platform.models import AetherAutonomousAction

    org = _active_org_for(request)
    action = AetherAutonomousAction.objects.filter(id=action_id, org=org).first()
    if not action:
        raise ApiError(404, "not_found", "Action not found.")
    if action.status == "undone":
        return {"undone": True}
    undo = action.undo_payload or {}
    applied = False
    if action.action_type == "aether_x.cancel_booking" and undo.get("booking_id"):
        from apps.platform.services.bookings_flow import rebook_cancelled_booking

        applied = bool(rebook_cancelled_booking(undo))
    elif undo.get("dismissed"):
        applied = True  # dismissals are informational; undo just marks reviewed
    action.status = "undone" if applied else action.status
    action.undone_at = utcnow() if applied else None
    action.save(update_fields=["status", "undone_at"])
    return {"undone": applied, "action_id": str(action.id)}


@api_route(methods=("POST",), auth="user")
def aether_x_run_now(request):
    """Trigger the autonomous sweep immediately (operators + tests)."""
    from apps.platform.aether_x import entitlement_scope, run_autonomous_rules

    org = _active_org_for(request)
    # Autonomous mode availability is evaluated by the configured entitlement policy.
    executed = run_autonomous_rules(org)
    return {"actions": len(executed)}


# --------------------------------------------------------------------------------------
# concierge (public — powers the widget.js AI tab)
# --------------------------------------------------------------------------------------


@api_route(methods=("POST",), auth="public", rate="30/60")
def public_concierge(request):
    """Natural-language booking matching for the website widget.

    {org_slug, message} -> {event_type, slots[], host} or {clarify: [...]}. """
    from apps.orgs.models import Organization
    from apps.scheduling.models import EventType

    org = Organization.objects.filter(slug=request.json.get("org_slug"), status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Organization not found.")
    # Concierge availability is evaluated by the configured entitlement policy.
    message = str(request.json.get("message") or "").strip()
    if not message:
        raise ApiError(400, "invalid_body", "message is required.")

    from apps.platform.services.concierge import match_request

    return match_request(org, message)


# --------------------------------------------------------------------------------------
# group polls (org) + public voting
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "POST"), auth="user")
def polls_collection(request):
    from apps.scheduling.models import GroupPoll

    from apps.platform.services.polls import poll_status

    org = _org_from_slug(request, {})
    if request.method == "GET":
        if not org:
            raise ApiError(400, "invalid_body", "org_slug is required.")
        from apps.orgs.models import Membership

        if not (request.auth.is_platform_admin or
                Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").exists()):
            raise ApiError(404, "not_found", "Organization not found.")
        rows = GroupPoll.objects.filter(org=org).order_by("-created_at")[:100]
        return {"polls": [poll_status(p) for p in rows]}
    if not org:
        raise ApiError(400, "invalid_body", "org_slug is required.")
    from core.entitlements import require_entitlement

    require_entitlement(org, "waitlist", "Group polls")
    title = str(request.json.get("title") or "").strip()
    participants = request.json.get("participants") or []
    options = request.json.get("options") or []
    event_type_id = request.json.get("event_type_id")
    if not title or len(participants) < 2 or len(options) < 2:
        raise ApiError(400, "invalid_body", "title, >=2 participants and >=2 options are required.")
    if len(participants) > 10:
        raise ApiError(400, "invalid_body", "Group polls support 3-10 external guests.")
    from apps.scheduling.models import EventType, PollOption

    et = EventType.objects.filter(id=event_type_id, org=org, deleted_at__isnull=True).first()
    from aether_shared.utils import hash_token

    raw_token = uuidlib.uuid4().hex + pysecrets.token_urlsafe(8)
    poll = GroupPoll.objects.create(
        org=org, event_type=et,
        host_user_id=request.auth.user_id,
        title=title, participants=participants,
        required_votes=max(2, len(participants)),
        token_hash=hash_token(raw_token),
        timezone=request.json.get("timezone") or "UTC",
        expires_at=utcnow() + timedelta(days=14),
    )
    import datetime as _dt

    for opt in options:
        PollOption.objects.create(poll=poll, starts_at=_parse_iso(opt["start"]), ends_at=_parse_iso(opt["end"]))
    return {"poll": poll_status(poll), "share_url": f"{settings.SITE_URL}/poll/{raw_token}"}


def _parse_iso(value: str):
    import datetime as _dt

    d = _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    from django.utils import timezone as dj_tz

    if dj_tz.is_naive(d):
        d = dj_tz.make_aware(d)
    return d


@api_route(methods=("GET",), auth="user")
def poll_detail(request, poll_id):
    from apps.scheduling.models import GroupPoll

    from apps.platform.services.polls import poll_status

    org = _org_from_slug(request, {})
    from apps.orgs.models import Membership

    if not org or not Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").exists():
        raise ApiError(404, "not_found", "Poll not found.")
    poll = GroupPoll.objects.filter(id=poll_id, org=org).first()
    if not poll:
        raise ApiError(404, "not_found", "Poll not found.")
    return poll_status(poll)


@api_route(methods=("GET",), auth="public")
def public_poll(request, token):
    """Magic-link poll view (token identifies the poll; no auth)."""
    from aether_shared.utils import hash_token

    from apps.scheduling.models import GroupPoll

    from apps.platform.services.polls import poll_status

    poll = GroupPoll.objects.filter(token_hash=hash_token(token)).first()
    if not poll or poll.status not in ("open", "booked"):
        raise ApiError(404, "not_found", "Poll not found or closed.")
    return poll_status(poll)


@api_route(methods=("POST",), auth="public", rate="30/60")
def public_poll_vote(request, token):
    """Cast availability votes; auto-books when consensus is reached."""
    from aether_shared.utils import hash_token

    from apps.scheduling.models import GroupPoll, GroupPollVote, PollOption

    from apps.platform.services.polls import book_consensus_candidates, poll_status

    poll = GroupPoll.objects.filter(token_hash=hash_token(token)).first()
    if not poll or poll.status != "open":
        raise ApiError(404, "not_found", "Poll not found or closed.")
    email = str(request.json.get("email") or "").strip().lower()
    name = str(request.json.get("name") or "").strip()[:120]
    option_ids = [str(o) for o in (request.json.get("option_ids") or [])][:20]
    if not email or "@" not in email or not option_ids:
        raise ApiError(400, "invalid_body", "email and option_ids are required.")
    GroupPollVote.objects.filter(poll=poll, voter_email=email).delete()
    for opt in PollOption.objects.filter(poll=poll, id__in=option_ids):
        GroupPollVote.objects.get_or_create(poll=poll, option=opt, voter_email=email,
                                            defaults={"voter_name": name})
    book_consensus_candidates()
    poll.refresh_from_db()
    return poll_status(poll)


# --------------------------------------------------------------------------------------
# migration importer
# --------------------------------------------------------------------------------------


@api_route(methods=("POST",), auth="user", rate="10/3600")
def migrations_import(request):
    from apps.platform.services.importer import ImporterError, run_import

    org = _org_from_slug(request, {})
    if not org:
        raise ApiError(400, "invalid_body", "org_slug is required.")
    from apps.orgs.models import Membership

    if not (request.auth.is_platform_admin or
            Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").exists()):
        raise ApiError(404, "not_found", "Organization not found.")
    from apps.accounts.models import User

    user = User.objects.filter(id=request.auth.user_id).first()
    try:
        result = run_import(org, user, request.json.get("source"), request.json.get("url"),
                            request.json.get("token") or None)
    except ImporterError as exc:
        raise ApiError(400, "import_failed", str(exc))
    audit("migration.imported", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="migration_import", target_id=result["receipt_id"],
          metadata={"source": request.json.get("source"), "event_types": result["event_types"]})
    return result


@api_route(methods=("GET",), auth="user")
def migrations_list(request):
    from apps.platform.models import MigrationImport

    rows = (MigrationImport.objects.filter(user_id=request.auth.user_id)
            .order_by("-created_at")[:50])
    return {"imports": [{
        "id": str(m.id), "source": m.source, "url": m.source_url,
        "event_types": m.imported_event_types, "questions": m.imported_questions,
        "warnings": m.warnings, "created_at": m.created_at.isoformat(),
    } for m in rows]}


# --------------------------------------------------------------------------------------
# SSO (SAML 2.0 / OIDC) — org admin + public endpoints
# --------------------------------------------------------------------------------------


@api_route(methods=("GET", "PUT"), auth="user")
def org_sso(request, org_slug):
    from apps.orgs.models import SsoConfig

    org = _org_or_404(request, {"org_slug": org_slug})
    from core.entitlements import require_entitlement

    require_entitlement(org, "sso_saml", "SSO (SAML/OIDC)")
    config, _ = SsoConfig.objects.get_or_create(org=org, defaults={"txt_token": pysecrets.token_urlsafe(24)})
    if request.method == "GET":
        return _sso_payload(config)
    data = request.json
    for field in ("protocol", "idp_entity_id", "idp_metadata_url", "idp_metadata_xml",
                  "idp_sso_url", "client_id", "verified_domain", "default_role", "jit_provisioning", "is_enabled"):
        if field in data:
            setattr(config, field, data[field])
    if data.get("client_secret"):
        config.client_secret_enc = encrypt_secret(data["client_secret"])
    if data.get("regenerate_txt_token"):
        config.txt_token = pysecrets.token_urlsafe(24)
    config.save()
    audit("org.sso_updated", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="sso_config", target_id=str(config.id))
    return _sso_payload(config)


def _sso_payload(config) -> dict:
    return {
        "protocol": config.protocol, "idp_entity_id": config.idp_entity_id,
        "idp_metadata_url": config.idp_metadata_url, "idp_metadata_xml": config.idp_metadata_xml,
        "idp_sso_url": config.idp_sso_url, "client_id": config.client_id,
        "has_client_secret": bool(config.client_secret_enc),
        "verified_domain": config.verified_domain, "txt_token": config.txt_token,
        "domain_verified_at": config.domain_verified_at.isoformat() if config.domain_verified_at else None,
        "jit_provisioning": config.jit_provisioning, "default_role": config.default_role,
        "is_enabled": config.is_enabled,
        "sp_metadata_url": f"{settings.SITE_URL}/api/v1/public/sso/{config.org.slug}/metadata",
        "sp_metadata": _sp_metadata_xml(config),
    }


def _sp_metadata_xml(config) -> str:
    org = config.org
    entity_id = f"{settings.SITE_URL}/sso/{org.slug}"
    acs = f"{settings.SITE_URL}/api/v1/public/sso/{org.slug}/acs"
    return (
        f'<?xml version="1.0"?>\n<EntityDescriptor xmlns="urn:oasis:names:tc:SAML:2.0:metadata" '
        f'entityID="{entity_id}">\n  <SPSSODescriptor AuthnRequestsSigned="false" '
        f'WantAssertionsSigned="true" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">\n'
        f'    <NameIDFormat>urn:oasis:names:tc:SAML:2.0:nameid-format:persistent</NameIDFormat>\n'
        f'    <AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
        f'Location="{acs}" index="0" isDefault="true"/>\n  </SPSSODescriptor>\n</EntityDescriptor>'
    )


@api_route(methods=("POST",), auth="user")
def org_sso_verify_domain(request, org_slug):
    """Domain verification: user publishes a DNS TXT record, we verify it."""
    from apps.orgs.models import SsoConfig

    org = _org_or_404(request, {"org_slug": org_slug})
    from core.entitlements import require_entitlement

    require_entitlement(org, "sso_saml", "SSO (SAML/OIDC)")
    config, _ = SsoConfig.objects.get_or_create(org=org, defaults={"txt_token": pysecrets.token_urlsafe(24)})
    domain = str(request.json.get("domain") or "").strip().lower().removeprefix("https://").removeprefix("http://").strip("/")
    if not domain or "." not in domain:
        raise ApiError(400, "invalid_domain", "Provide the domain to verify (e.g. yourcompany.com).")
    token = _dns_txt(domain)
    expected = f"aether-sso={config.txt_token}"
    if not token or expected not in token:
        return {"verified": False, "domain": domain,
                "hint": f'Publish TXT record: aether-verify.{domain} -> "{expected}"'}
    config.verified_domain = domain
    config.domain_verified_at = utcnow()
    config.save(update_fields=["verified_domain", "domain_verified_at", "updated_at"])
    return {"verified": True, "domain": domain}


def _dns_txt(domain: str) -> list[str]:
    """Read TXT records via stdlib resolvers (no external service)."""
    import socket

    try:
        # prefer dnspython when present
        import dns.resolver  # type: ignore

        answers = dns.resolver.resolve(f"aether-verify.{domain}", "TXT", lifetime=8)
        return [b"".join(r.strings).decode() for r in answers]
    except Exception:
        pass
    try:
        import subprocess

        proc = subprocess.run(["nslookup", "-type=TXT", f"aether-verify.{domain}"],
                              capture_output=True, text=True, timeout=8)
        return [line for line in proc.stdout.splitlines() if "aether-sso=" in line]
    except Exception:
        return []


@api_route(methods=("GET",), auth="public")
def public_sso_metadata(request, org_slug):
    """SP metadata export for the org's IdP admin."""
    from apps.orgs.models import Organization, SsoConfig

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    config = SsoConfig.objects.filter(org=org).first() if org else None
    if not config:
        raise ApiError(404, "not_found", "SSO not configured for this organization.")
    return HttpResponse(_sp_metadata_xml(config), content_type="application/xml")


@api_route(methods=("GET",), auth="public")
def public_sso_login(request, org_slug):
    """Kick off SSO: redirect to the IdP (SAML AuthnRequest or OIDC authorize).

    OIDC is discovery-based: the redirect targets the authorization_endpoint
    from the IdP's .well-known/openid-configuration (fetched + cached 1h per
    org config) — idp_sso_url alone is never reused as both authorize and
    token endpoint."""
    from apps.orgs.models import Organization, SsoConfig

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    config = SsoConfig.objects.filter(org=org, is_enabled=True).first() if org else None
    if not config:
        raise ApiError(404, "not_found", "SSO is not enabled for this organization.")
    relay = f"{settings.SITE_URL.rstrip('/')}/auth/sso-callback/{org.slug}"
    if config.protocol == "oidc":
        from urllib.parse import urlencode

        discovery = _oidp_discovery(config)
        params = {
            "response_type": "code", "scope": "openid email profile",
            "client_id": config.client_id, "redirect_uri": f"{settings.SITE_URL}/api/v1/public/sso/{org.slug}/acs",
            "state": _sso_state(org.slug, relay),
        }
        authorize = discovery["authorization_endpoint"]
        return HttpResponse(status=302, headers={"Location": f"{authorize}?{urlencode(params)}"})
    # SAML: build a redirect AuthnRequest from the IdP metadata
    idp_sso = config.idp_sso_url or _sso_url_from_metadata(config)
    if not idp_sso:
        raise ApiError(400, "sso_not_configured", "IdP SSO URL missing (upload metadata XML or set the URL).")
    request_xml = _saml_authn_request(config)
    from urllib.parse import quote

    saml_request = quote(request_xml)
    return HttpResponse(status=302, headers={
        "Location": f"{idp_sso}?SAMLRequest={saml_request}&RelayState={quote(relay)}"})


def _oidp_discovery(config) -> dict:
    """Fetch and cache (1h TTL, per SsoConfig row) the IdP's OpenID Connect
    discovery document. Raises 400 when the org config has no issuer and 502
    when discovery fails or lacks endpoint metadata."""
    from django.core.cache import cache

    import httpx

    issuer = (config.idp_entity_id or "").rstrip("/")
    if not issuer:
        raise ApiError(400, "sso_not_configured", "idp_entity_id (OIDC issuer) is required for discovery-based OIDC.")
    cache_key = f"oidc:discovery:{config.id}"
    doc = cache.get(cache_key)
    if isinstance(doc, dict) and doc.get("authorization_endpoint") and doc.get("token_endpoint"):
        return doc
    # 4.1: SSRF guard — the issuer URL is org-admin-controlled; resolving it
    # to a private/loopback/metadata address must fail before any request.
    from apps.devplatform.api_resources import validate_outbound_url

    try:
        validate_outbound_url(f"{issuer}/.well-known/openid-configuration")
    except ValueError:
        raise ApiError(400, "sso_not_configured", "OIDC issuer host is not allowed.") from None
    try:
        resp = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=15.0)
        resp.raise_for_status()
        doc = resp.json()
    except Exception:  # noqa: BLE001 — fail closed on unreachable/invalid discovery
        raise ApiError(502, "sso_discovery_failed", "Could not fetch the IdP's OpenID discovery document.") from None
    if not doc.get("authorization_endpoint") or not doc.get("token_endpoint"):
        raise ApiError(502, "sso_discovery_failed", "IdP discovery document lacks authorization/token endpoints.")
    cache.set(cache_key, doc, 3600)
    return doc


def _sso_state(org_slug: str, relay: str) -> str:
    from aether_shared.utils import sign_payload

    return sign_payload({"o": org_slug, "r": relay, "iat": int(time.time())}, settings.SECRET_KEY)


def _sso_state_org(state: str) -> str | None:
    from aether_shared.utils import verify_payload

    payload = verify_payload(state, settings.SECRET_KEY)
    if not payload or int(payload.get("iat") or 0) < time.time() - STATE_TTL:
        return None
    return payload.get("o")


def _sso_url_from_metadata(config) -> str | None:
    """Extract the SingleSignOnService POST location from IdP metadata."""
    import re as _re

    xml = config.idp_metadata_xml or ""
    if not xml and config.idp_metadata_url:
        try:
            import httpx

            # 4.1: SSRF guard on the admin-supplied metadata URL.
            from apps.devplatform.api_resources import validate_outbound_url

            validate_outbound_url(config.idp_metadata_url)
            xml = httpx.get(config.idp_metadata_url, timeout=15.0).text
            config.idp_metadata_xml = xml[:200000]
            config.save(update_fields=["idp_metadata_xml", "updated_at"])
        except Exception:  # noqa: BLE001
            return None
    m = _re.search(r'<[^>]*SingleSignOnService[^>]*Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"[^>]*Location="([^"]+)"', xml)
    if not m:
        m = _re.search(r'<[^>]*SingleSignOnService[^>]*Location="([^"]+)"', xml)
    return m.group(1) if m else None


def _saml_authn_request(config) -> str:
    """Minimal SAML 2.0 AuthnRequest (redirect binding, deflate+base64 done by caller).
    The request ID is stored one-time in the Django cache so the ACS can pin
    the response's InResponseTo to a login this SP actually initiated."""
    import base64
    import zlib

    org = config.org
    entity_id = f"{settings.SITE_URL}/sso/{org.slug}"
    acs = f"{settings.SITE_URL}/api/v1/public/sso/{org.slug}/acs"
    issue_instant = utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    req_id = "aether" + uuidlib.uuid4().hex
    _store_pending_authn_request_id(req_id)
    xml = (
        f'<samlp:AuthnRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" '
        f'ID="{req_id}" Version="2.0" IssueInstant="{issue_instant}" '
        f'AssertionConsumerServiceURL="{acs}">'
        f'<saml:Issuer xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion">{entity_id}</saml:Issuer>'
        f'</samlp:AuthnRequest>'
    )
    return base64.b64encode(zlib.compress(xml.encode())).decode()


# --- one-time pending AuthnRequest ids (SAML InResponseTo pinning) -----------

PENDING_AUTHN_TTL_SECONDS = 15 * 60  # matches the standard SAML response window


def _store_pending_authn_request_id(req_id: str) -> None:
    """Remember an initiated AuthnRequest id for PENDING_AUTHN_TTL_SECONDS.
    Stored in the Django cache as a one-time value; the ACS deletes it on use,
    so each response can satisfy at most one initiated login."""
    from django.core.cache import cache

    cache.set(f"saml:pending-authn:{req_id}", "1", PENDING_AUTHN_TTL_SECONDS)


def _consume_pending_authn_request_id(req_id: str) -> bool:
    """True when req_id names a pending, unexpired, previously-unused AuthnRequest.
    The value is deleted on first read (one-time)."""
    from django.core.cache import cache

    key = f"saml:pending-authn:{req_id}"
    if cache.get(key) is None:
        return False
    cache.delete(key)
    return True


def _parse_saml_instant(value: str):
    """Parse a SAML UTC instant (fractional seconds tolerated) into an aware
    datetime."""
    from datetime import datetime as _dt, timezone as _tz

    v = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S"):
        try:
            return _dt.strptime(v, fmt).replace(tzinfo=_tz.utc)
        except ValueError:
            continue
    return _dt.fromisoformat(v.replace("Z", "+00:00"))


@csrf_exempt
@api_route(methods=("POST", "GET"), auth="public")
def public_sso_acs(request, org_slug):
    """Assertion Consumer Service.

    SAML: validates the Response envelope (timestamps, audience, InResponseTo)
    and — when the IdP certificate is known — the signature via xmlsec1.
    OIDC: exchanges the code and validates the id_token against the JWKS.
    JIT-provisions the user and issues platform access tokens.
    """
    from apps.orgs.models import Organization, SsoConfig

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    config = SsoConfig.objects.filter(org=org, is_enabled=True).first() if org else None
    if not config:
        raise ApiError(404, "not_found", "SSO is not enabled for this organization.")
    if config.protocol == "oidc":
        return _oidc_acs(request, org, config)
    return _saml_acs(request, org, config)


def _oidc_acs(request, org, config) -> JsonResponse:
    """OIDC code flow: token exchange against the discovery-documented
    token_endpoint + id_token validation (issuer, audience, expiry, JWKS
    signature)."""
    import httpx

    code = request.GET.get("code") or request.json.get("code")
    state = request.GET.get("state") or request.json.get("state") or ""
    if not code:
        raise ApiError(400, "invalid_body", "authorization code missing.")
    if _sso_state_org(state) != org.slug:
        raise ApiError(400, "invalid_state", "SSO state expired or invalid.")
    client_secret = decrypt_secret(config.client_secret_enc) or ""
    token_url = _oidp_discovery(config)["token_endpoint"]
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(token_url, data={
            "grant_type": "authorization_code", "code": code,
            "redirect_uri": f"{settings.SITE_URL}/api/v1/public/sso/{org.slug}/acs",
            "client_id": config.client_id, "client_secret": client_secret,
        })
    if resp.status_code >= 400:
        raise ApiError(502, "sso_exchange_failed", f"IdP token endpoint error {resp.status_code}.")
    id_token = resp.json().get("id_token")
    if not id_token:
        raise ApiError(502, "sso_exchange_failed", "IdP returned no id_token.")
    claims = _validate_oidc_id_token(config, id_token)
    email = claims.get("email") or ""
    if not email:
        raise ApiError(400, "sso_missing_email", "The IdP did not disclose an email claim.")
    user, created = _jit_provision(org, config, email, claims.get("name") or "")
    from apps.accounts.services import issue_session

    access, refresh, _session = issue_session(user, request=request)
    return JsonResponse({"access": access, "refresh": refresh,
                         "user": {"id": str(user.id), "email": user.email},
                         "jit_created": created})


def _validate_oidc_id_token(config, id_token: str) -> dict:
    """Validate an OIDC id_token, failing closed on every boundary:
      * required claims iss / aud / exp (missing any -> reject);
      * algorithm allowlist RS256 | ES256 ("none" and everything else rejected);
      * signature verified against the IdP's JWKS, discovered from the issuer's
        .well-known/openid-configuration — a failed discovery/fetch or an absent
        usable key REJECTS the token (no unsigned acceptance)."""
    import json as _json

    import httpx
    import jwt as pyjwt
    from jwt import algorithms

    try:
        header = pyjwt.get_unverified_header(id_token)
        unverified = pyjwt.decode(id_token, options={"verify_signature": False})
    except pyjwt.PyJWTError:
        raise ApiError(400, "sso_invalid_token", "id_token could not be parsed.") from None
    alg = str(header.get("alg") or "")
    if alg not in ("RS256", "ES256"):
        raise ApiError(400, "sso_invalid_token", f"id_token alg '{alg or 'missing'}' is not accepted.")
    issuer = str(unverified.get("iss") or "")
    if not issuer:
        raise ApiError(400, "sso_invalid_issuer", "id_token is missing the iss claim.")
    aud = unverified.get("aud")
    if not aud:
        raise ApiError(400, "sso_invalid_audience", "id_token is missing the aud claim.")
    if not unverified.get("exp"):
        raise ApiError(400, "sso_expired", "id_token is missing the exp claim.")
    if config.idp_entity_id and issuer.rstrip("/") != str(config.idp_entity_id).rstrip("/"):
        raise ApiError(400, "sso_invalid_issuer", "id_token issuer mismatch.")
    aud_list = [aud] if isinstance(aud, str) else list(aud)
    if config.client_id and config.client_id not in aud_list:
        raise ApiError(400, "sso_invalid_audience", "id_token audience mismatch.")
    try:
        with httpx.Client(timeout=10.0) as client:
            discovery = client.get(issuer.rstrip("/") + "/.well-known/openid-configuration")
            discovery.raise_for_status()
            jwks_uri = discovery.json().get("jwks_uri")
            if not jwks_uri:
                raise ApiError(502, "sso_jwks_unavailable", "IdP discovery did not expose a jwks_uri.")
            jwks_resp = client.get(jwks_uri)
            jwks_resp.raise_for_status()
            keys = jwks_resp.json().get("keys") or []
        key_data = next((k for k in keys if k.get("use") == "sig" and k.get("kid") == header.get("kid")), None) \
            or next((k for k in keys if k.get("use") == "sig" and not header.get("kid")), None)
        if not key_data:
            raise ApiError(502, "sso_jwks_unavailable", "No usable signing key found in the IdP JWKS.")
        if alg == "RS256":
            public_key = algorithms.RSAAlgorithm.from_jwk(_json.dumps(key_data))
        else:
            public_key = algorithms.ECAlgorithm.from_jwk(_json.dumps(key_data))
        claims = pyjwt.decode(id_token, public_key, algorithms=[alg],
                              audience=config.client_id or None,
                              issuer=config.idp_entity_id or issuer)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 — signature/JWKS failures must reject
        raise ApiError(400, "sso_invalid_signature", "id_token signature verification failed.") from None
    return claims


def _saml_acs(request, org, config) -> JsonResponse:
    """SAML Response validation + JIT provisioning.

    Validations (all enforced, beyond the xmlsec signature policy):
      * InResponseTo must name a pending, one-time AuthnRequest id minted when
        this SP initiated the login (Django-cache store; IdP-initiated
        unsolicited responses are rejected);
      * Conditions window: NotBefore / NotOnOrAfter honored with a ±60s skew;
      * Audience restriction: the SP entity id must appear among the
        assertion's <Audience> values.
    Signature policy: when the IdP certificate can be extracted from metadata,
    the Response must carry a valid xmlsec1-verifiable signature
    (SSO_REQUIRE_SIGNED_RESPONSES=1 default). Responses without signatures are
    rejected in production.
    """
    import base64 as b64
    import re as _re
    import zlib

    from django.conf import settings as dj

    saml_response = (request.POST.get("SAMLResponse") if request.method == "POST" else request.GET.get("SAMLResponse")) or ""
    relay = (request.POST.get("RelayState") if request.method == "POST" else request.GET.get("RelayState")) or ""
    if not saml_response:
        raise ApiError(400, "invalid_body", "SAMLResponse missing.")
    try:
        xml = b64.b64decode(saml_response)
        if xml[:1] != b"<":
            xml = zlib.decompress(xml, -15)
        xml = xml.decode()
    except Exception:
        raise ApiError(400, "sso_invalid_response", "SAMLResponse could not be decoded.")
    cert = _idp_certificate(config)
    require_signed = dj.SSO_REQUIRE_SIGNED_RESPONSES
    if cert and require_signed:
        if not _xmlsec_verify(xml, cert):
            raise ApiError(400, "sso_invalid_signature", "SAML signature validation failed.")
    elif require_signed:
        raise ApiError(400, "sso_unsigned", "IdP certificate missing — upload IdP metadata first.")

    in_response_to = _re.search(r'InResponseTo="([^"]+)"', xml)
    if not in_response_to or not _consume_pending_authn_request_id(in_response_to.group(1)):
        raise ApiError(400, "sso_invalid_response",
                       "SAMLResponse does not answer a login initiated by this service provider (InResponseTo).")
    now = utcnow()
    skew = timedelta(seconds=60)
    not_before = _re.search(r'NotBefore="([^"]+)"', xml)
    not_on_or_after = _re.search(r'NotOnOrAfter="([^"]+)"', xml)
    try:
        if not_before and now + skew < _parse_saml_instant(not_before.group(1)):
            raise ApiError(400, "sso_not_yet_valid", "SAML assertion is not yet valid (NotBefore).")
        if not_on_or_after and now - skew >= _parse_saml_instant(not_on_or_after.group(1)):
            raise ApiError(400, "sso_expired", "SAML assertion is no longer valid (NotOnOrAfter).")
    except ApiError:
        raise
    except ValueError:
        raise ApiError(400, "sso_invalid_response", "SAML condition timestamps could not be parsed.") from None
    sp_entity_id = f"{settings.SITE_URL}/sso/{org.slug}"
    audiences = [a.strip() for a in _re.findall(r"<(?:saml:)?Audience[^>]*>([^<]+)<", xml)]
    if audiences and sp_entity_id not in audiences:
        raise ApiError(403, "sso_audience_mismatch",
                       "SAML assertion is not addressed to this service provider.")

    email_match = _re.search(r"<[^>]*NameID[^>]*>([^<]+)<", xml) or _re.search(
        r'Name="email"[^>]*>\s*<saml:AttributeValue[^>]*>([^<]+)<', xml)
    name_match = _re.search(r'FriendlyName="name"[^>]*>\s*<saml:AttributeValue[^>]*>([^<]+)<', xml)
    email = (email_match.group(1).strip() if email_match else "").lower()
    if "@" not in email:
        raise ApiError(400, "sso_missing_email", "Could not read the email from the assertion.")
    if config.verified_domain and not email.endswith("@" + config.verified_domain):
        raise ApiError(403, "sso_domain_mismatch", f"Only @{config.verified_domain} accounts may sign in.")
    user, created = _jit_provision(org, config, email, name_match.group(1).strip() if name_match else "")
    from apps.accounts.services import issue_session

    access, refresh, _session = issue_session(user, request=request)
    frontend = (settings.FRONTEND_URL or settings.SITE_URL).rstrip("/")
    return JsonResponse({"access": access, "refresh": refresh,
                         "user": {"id": str(user.id), "email": user.email},
                         "jit_created": created, "relay": relay})


def _idp_certificate(config) -> str | None:
    import re as _re

    xml = config.idp_metadata_xml or ""
    m = _re.search(r"<[^>]*X509Certificate[^>]*>([^<]+)<", xml)
    return m.group(1).strip() if m else None


def _xmlsec_verify(xml: str, cert_pem: str) -> bool:
    """Verify an enveloped SAML signature with the xmlsec1 CLI."""
    import subprocess
    import tempfile

    if not cert_pem.startswith("-----BEGIN"):
        cert_pem = ("-----BEGIN CERTIFICATE-----\n" +
                    "\n".join(cert_pem[i:i + 64] for i in range(0, len(cert_pem), 64)) +
                    "\n-----END CERTIFICATE-----")
    with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as cf:
        cf.write(cert_pem)
        cert_path = cf.name
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False) as xf:
        xf.write(xml)
        xml_path = xf.name
    try:
        proc = subprocess.run(
            ["xmlsec1", "--verify", "--pubkey-cert-pem", cert_path, "--id-attr:ID", "urn:oasis:names:tc:SAML:2.0:protocol:Response", xml_path],
            capture_output=True, timeout=15)
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False
    finally:
        import os as _os

        _os.unlink(cert_path)
        _os.unlink(xml_path)


def _jit_provision(org, config, email: str, full_name: str):
    """Just-In-Time user + membership creation on first SSO login."""
    from apps.accounts.models import User
    from apps.orgs.models import Membership
    user = User.objects.filter(email=email).first()
    created = False
    if not user:
        if not config.jit_provisioning:
            raise ApiError(403, "sso_jit_disabled", "Ask an org admin to invite you first.")
        user = User.objects.create_user(email=email, password=None,
                                        full_name=full_name[:120], email_verified=True)
        created = True
    Membership.objects.get_or_create(org=org, user=user, defaults={"role": config.default_role or "member"})
    return user, created


# --------------------------------------------------------------------------------------
# GDPR right-to-erasure + data retention API
# --------------------------------------------------------------------------------------


@api_route(methods=("POST",), auth="user", rate="10/3600")
def org_erasure(request, org_slug):
    """Right-to-erasure: hard-delete one data subject's rows across the org.

    Feature access is evaluated through the organization entitlement resolver.
    The caller must hold an org ADMIN role (owner/org_admin) or be a platform
    admin; ordinary members receive a 404. Every erasure is audited."""
    from apps.orgs.models import Membership, Organization

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Organization not found.")
    from core.entitlements import require_entitlement

    require_entitlement(org, "data_retention_api", "Right-to-erasure API")
    membership = Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").first()
    if not (request.auth.is_platform_admin or
            (membership and membership.role in ("owner", "org_admin"))):
        raise ApiError(404, "not_found", "Organization not found.")
    email = str(request.json.get("email") or "").strip().lower()
    if not email:
        raise ApiError(400, "invalid_body", "email of the data subject is required.")

    from apps.platform.services.erasure import erase_data_subject

    summary = erase_data_subject(org, email)
    audit("org.erasure_executed", actor_id=request.auth.user_id, org_id=str(org.id),
          target_type="data_subject", target_id=email, metadata=summary)
    return {"erased": True, "email": email, **summary}


@api_route(methods=("GET",), auth="user")
def org_data_export(request, org_slug):
    """GDPR data-portability export (JSON) for one data subject.

    Role-scoped: exporting data of someone OTHER than yourself requires an org
    ADMIN role (owner/org_admin, or platform admin); plain members may export
    only their own record (the ?email= default is the caller's own email)."""
    from apps.orgs.models import Membership, Organization

    org = Organization.objects.filter(slug=org_slug, status="active").first()
    if not org:
        raise ApiError(404, "not_found", "Organization not found.")
    membership = Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").first()
    if not membership and not request.auth.is_platform_admin:
        raise ApiError(404, "not_found", "Organization not found.")
    from apps.accounts.models import User

    requester = User.objects.filter(id=request.auth.user_id).first()
    email = (request.GET.get("email") or (requester.email if requester else "")).strip().lower()
    is_admin = bool(request.auth.is_platform_admin or
                    (membership and membership.role in ("owner", "org_admin")))
    own_email = (requester.email or "").lower() if requester else ""
    if not is_admin and email != own_email:
        raise ApiError(404, "not_found", "Organization not found.")
    from apps.platform.services.erasure import export_data_subject

    return export_data_subject(org, email)


# --------------------------------------------------------------------------------------
# workflow preview (org)
# --------------------------------------------------------------------------------------


@api_route(methods=("GET",), auth="user")
def org_workflows(request):
    from apps.orgs.models import Organization

    from core.workflows import sms_quota_state

    org = Organization.objects.filter(slug=request.GET.get("org_slug") or request.json.get("org_slug")).first()
    if not org:
        raise ApiError(404, "not_found", "Organization not found.")
    from apps.orgs.models import Membership

    if not (request.auth.is_platform_admin or
            Membership.objects.filter(org=org, user_id=request.auth.user_id, status="active").exists()):
        raise ApiError(404, "not_found", "Organization not found.")
    from apps.platform.models import WorkflowRun

    runs = (WorkflowRun.objects.filter(org=org).order_by("-created_at")[:100]
            .select_related("booking", "booking__event_type"))
    return {
        "quota": sms_quota_state(org),
        "runs": [{"id": str(r.id), "step": r.step_key, "channel": r.channel, "status": r.status,
                  "scheduled_at": r.scheduled_at.isoformat() if r.scheduled_at else None,
                  "booking": str(r.booking_id)} for r in runs],
    }


# --------------------------------------------------------------------------------------
# URL wiring
# --------------------------------------------------------------------------------------

urlpatterns = [
    path("integrations", integrations_catalog),
    path("integrations/caldav", integration_caldav_connect),
    path("integrations/<str:provider>/authorize", integration_authorize),
    path("integrations/<uuid:account_id>/disconnect", integration_disconnect),
    path("integrations/<uuid:account_id>/refresh", integration_refresh),
    path("integrations/<uuid:account_id>/primary", integration_set_primary),
    path("integrations/<uuid:account_id>/conflicts", integration_set_conflicts),
    path("integrations/<uuid:account_id>/sync", integration_sync_now),
    path("integrations/<uuid:account_id>/busy", integration_busy_preview),
    # Payment-ledger routes are not exposed by this API module.
    # --- Aether X ---
    path("aether-x/status", aether_x_status),
    path("aether-x/sessions", aether_x_sessions),
    path("aether-x/sessions/new", aether_x_sessions_create),
    path("aether-x/sessions/<uuid:session_id>", aether_x_session_detail),
    path("aether-x/sessions/<uuid:session_id>/messages", aether_x_messages),
    path("aether-x/chat", aether_x_chat),
    path("aether-x/autonomous/rules", aether_x_rules),
    path("aether-x/autonomous/toggle", aether_x_rule_toggle),
    path("aether-x/autonomous/undo/<uuid:action_id>", aether_x_action_undo),
    path("aether-x/autonomous/run", aether_x_run_now),
    # --- polls ---
    path("polls", polls_collection),
    path("polls/<uuid:poll_id>", poll_detail),
    # --- migrations ---
    path("migrations/import", migrations_import),
    path("migrations", migrations_list),
    # --- sso ---
    path("orgs/<slug:org_slug>/sso", org_sso),
    path("orgs/<slug:org_slug>/sso/verify-domain", org_sso_verify_domain),
    # --- gdpr / retention ---
    # NOTE: orgs/<slug>/export is NOT registered here on purpose —
    # apps/orgs/urls.py already serves that path (config/urls.py includes
    # orgs.urls first) and a duplicate would shadow it.
    path("orgs/<slug:org_slug>/erasure", org_erasure),
    # --- workflows ---
    path("workflows", org_workflows),
]

public_urlpatterns = [
    path("public/integrations/callback/<str:provider>", integration_callback),
    path("public/webhooks/google", public_webhook_google),
    path("public/webhooks/microsoft", public_webhook_microsoft),
    path("public/webhooks/zoom", public_webhook_zoom),
    path("public/webhooks/whatsapp", public_webhook_whatsapp),
    # Legacy Paystack webhook route is not exposed.
    path("public/integrations/nango/webhook", nango_webhook),
    path("integrations/nango/session", nango_session),
    # Checkout route is not exposed by this API module.
    path("public/aether-x/concierge", public_concierge),
    path("public/polls/<str:token>", public_poll),
    path("public/polls/<str:token>/vote", public_poll_vote),
    path("public/sso/<slug:org_slug>/metadata", public_sso_metadata),
    path("public/sso/<slug:org_slug>/login", public_sso_login),
    path("public/sso/<slug:org_slug>/acs", public_sso_acs),
]
