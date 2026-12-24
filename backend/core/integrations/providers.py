"""Integration provider registry — OAuth 2.0 authorize URLs, token exchange,
token refresh and credential flows for every supported provider.

Providers: google (Calendar + Gmail + Meet), microsoft (Outlook/M365/Teams),
zoom, caldav (Apple iCloud & generic — basic auth, no OAuth), hubspot,
salesforce, slack, whatsapp (WhatsApp Cloud API — token from .env, not OAuth).

Every client id/secret comes from environment variables (.env placeholders —
nothing is hardcoded). HTTP via httpx with strict timeouts; all errors raise
IntegrationError which the API layer maps to 502/400 responses.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

import httpx

from core.api import ApiError

TOKEN_TOLERANCE_SECONDS = 60


class IntegrationError(Exception):
    """Raised for any upstream integration failure (mapped to ApiError 502)."""

    def __init__(self, provider: str, message: str, status: int = 502):
        super().__init__(message)
        self.provider = provider
        self.message = message
        self.status = status

    def to_api_error(self) -> ApiError:
        return ApiError(self.status, "integration_error", f"{self.provider}: {self.message}",
                        details={"provider": self.provider})


@dataclass
class OAuthConfig:
    authorize_url: str
    token_url: str
    client_id_env: str
    client_secret_env: str
    scopes: list[str]
    extra_auth_params: dict | None = None
    uses_pkce: bool = False


# Scopes chosen for calendar sync + conferencing + CRM operations.
OAUTH_CONFIGS: dict[str, OAuthConfig] = {
    "google": OAuthConfig(
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        client_id_env="GOOGLE_CLIENT_ID",
        client_secret_env="GOOGLE_CLIENT_SECRET",
        scopes=[
            "openid", "email", "profile",
            "https://www.googleapis.com/auth/calendar",
            "https://www.googleapis.com/auth/calendar.events",
            "https://www.googleapis.com/auth/gmail.send",
        ],
        extra_auth_params={"access_type": "offline", "prompt": "consent"},
    ),
    "microsoft": OAuthConfig(
        authorize_url="https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        token_url="https://login.microsoftonline.com/common/oauth2/v2.0/token",
        client_id_env="MICROSOFT_CLIENT_ID",
        client_secret_env="MICROSOFT_CLIENT_SECRET",
        scopes=[
            "openid", "email", "profile", "offline_access",
            "https://graph.microsoft.com/Calendars.ReadWrite",
            "https://graph.microsoft.com/OnlineMeetings.ReadWrite",
            "https://graph.microsoft.com/Mail.Send",
        ],
    ),
    "zoom": OAuthConfig(
        authorize_url="https://zoom.us/oauth/authorize",
        token_url="https://zoom.us/oauth/token",
        client_id_env="ZOOM_CLIENT_ID",
        client_secret_env="ZOOM_CLIENT_SECRET",
        scopes=["meeting:write:meeting:admin", "meeting:read:meeting:admin", "user:read:user:admin"],
    ),
    "hubspot": OAuthConfig(
        authorize_url="https://app.hubspot.com/oauth/authorize",
        token_url="https://api.hubapi.com/oauth/v1/token",
        client_id_env="HUBSPOT_CLIENT_ID",
        client_secret_env="HUBSPOT_CLIENT_SECRET",
        scopes=["crm.objects.contacts.write", "crm.objects.deals.write", "oauth"],
    ),
    "salesforce": OAuthConfig(
        authorize_url="https://login.salesforce.com/services/oauth2/authorize",
        token_url="https://login.salesforce.com/services/oauth2/token",
        client_id_env="SALESFORCE_CLIENT_ID",
        client_secret_env="SALESFORCE_CLIENT_SECRET",
        scopes=["api", "refresh_token", "offline_access"],
    ),
    "slack": OAuthConfig(
        authorize_url="https://slack.com/oauth/v2/authorize",
        token_url="https://slack.com/api/oauth.v2.access",
        client_id_env="SLACK_CLIENT_ID",
        client_secret_env="SLACK_CLIENT_SECRET",
        scopes=["chat:write", "channels:read", "incoming-webhook"],
    ),
}

# Providers whose credentials come straight from .env (no per-org OAuth).
STATIC_CREDENTIAL_PROVIDERS = {
    "caldav": ("CALDAV_USERNAME", "CALDAV_PASSWORD"),
    "whatsapp": ("WHATSAPP_PHONE_NUMBER_ID", None),
}


def provider_is_configured(provider: str) -> bool:
    cfg = OAUTH_CONFIGS.get(provider)
    if cfg:
        return bool(os.environ.get(cfg.client_id_env)) and bool(os.environ.get(cfg.client_secret_env))
    if provider == "caldav":
        return bool(os.environ.get("CALDAV_URL"))
    if provider == "whatsapp":
        return bool(os.environ.get("WHATSAPP_ACCESS_TOKEN"))
    return False


def redirect_uri(request, provider: str) -> str:
    base = os.environ.get("SITE_URL", "http://localhost:8000").rstrip("/")
    return f"{base}/api/v1/integrations/callback/{provider}"


def authorize_url(request, provider: str, state: str) -> str:
    """Build the provider consent redirect (OAuth 2.0 authorization code)."""
    if provider == "caldav":
        raise IntegrationError("caldav", "CalDAV uses username/password credentials, not OAuth.", 400)
    cfg = OAUTH_CONFIGS.get(provider)
    if not cfg:
        raise IntegrationError(provider, "Unknown provider.", 400)
    from urllib.parse import urlencode

    params = {
        "client_id": os.environ.get(cfg.client_id_env, ""),
        "redirect_uri": redirect_uri(request, provider),
        "response_type": "code",
        "scope": " ".join(cfg.scopes),
        "state": state,
        **(cfg.extra_auth_params or {}),
    }
    return f"{cfg.authorize_url}?{urlencode(params)}"


def exchange_code(provider: str, code: str, request) -> dict:
    """OAuth authorization code -> token payload (access_token, refresh_token, ...)."""
    cfg = OAUTH_CONFIGS.get(provider)
    if not cfg:
        raise IntegrationError(provider, "Unknown provider.", 400)
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(request, provider),
        "client_id": os.environ.get(cfg.client_id_env, ""),
        "client_secret": os.environ.get(cfg.client_secret_env, ""),
    }
    return _token_request(provider, cfg.token_url, data)


def refresh_token(provider: str, refresh_token_value: str) -> dict:
    """Rotate an OAuth refresh token. Zoom sends credentials via Basic auth."""
    cfg = OAUTH_CONFIGS.get(provider)
    if not cfg:
        raise IntegrationError(provider, "Unknown provider.", 400)
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token_value,
        "client_id": os.environ.get(cfg.client_id_env, ""),
        "client_secret": os.environ.get(cfg.client_secret_env, ""),
    }
    headers = {}
    if provider == "zoom":
        import base64

        basic = f"{os.environ.get(cfg.client_id_env, '')}:{os.environ.get(cfg.client_secret_env, '')}"
        headers["Authorization"] = "Basic " + base64.b64encode(basic.encode()).decode()
        data.pop("client_id"), data.pop("client_secret")
    return _token_request(provider, cfg.token_url, data, headers=headers)


def _token_request(provider: str, url: str, data: dict, headers: dict | None = None) -> dict:
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(url, data=data, headers=headers or {})
    except httpx.HTTPError as exc:
        raise IntegrationError(provider, f"token endpoint unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise IntegrationError(provider, f"token exchange failed ({resp.status_code}): {resp.text[:200]}")
    return resp.json()


def expires_at_from(payload: dict):
    """Token payload -> aware datetime (expires_in seconds, 60s tolerance)."""
    from aether_shared.utils import utcnow

    seconds = int(payload.get("expires_in") or 3600)
    return utcnow() + __import__("datetime").timedelta(seconds=max(30, seconds - TOKEN_TOLERANCE_SECONDS))


def token_expiry_status(expires_at) -> str:
    """ok | expiring (<15 min) | expired."""
    if expires_at is None:
        return "ok"
    from aether_shared.utils import utcnow

    delta = (expires_at - utcnow()).total_seconds()
    if delta <= 0:
        return "expired"
    if delta < 15 * 60:
        return "expiring"
    return "ok"


# ---------------------------------------------------------------------------
# simple bearer/API helpers used by the service modules
# ---------------------------------------------------------------------------


def http_get(provider: str, url: str, *, token: str | None = None, headers: dict | None = None,
             params: dict | None = None) -> dict | list:
    return _request_json(provider, "GET", url, token=token, headers=headers, params=params)


def http_post(provider: str, url: str, *, token: str | None = None, headers: dict | None = None,
              json_body=None, data=None) -> dict | list:
    return _request_json(provider, "POST", url, token=token, headers=headers, json_body=json_body, data=data)


def http_patch(provider: str, url: str, *, token: str | None = None, headers: dict | None = None,
               json_body=None) -> dict | list:
    return _request_json(provider, "PATCH", url, token=token, headers=headers, json_body=json_body)


def http_delete(provider: str, url: str, *, token: str | None = None, headers: dict | None = None) -> None:
    _request_json(provider, "DELETE", url, token=token, headers=headers)


def _request_json(provider: str, method: str, url: str, *, token=None, headers=None,
                  params=None, json_body=None, data=None):
    hdrs = {"Authorization": f"Bearer {token}"} if token else {}
    hdrs.update(headers or {})
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.request(method, url, headers=hdrs, params=params, json=json_body, data=data)
    except httpx.HTTPError as exc:
        raise IntegrationError(provider, f"{method} {url} failed: {exc}") from exc
    if resp.status_code >= 400:
        raise IntegrationError(provider, f"{method} {url} -> {resp.status_code}: {resp.text[:200]}",
                               status=502 if resp.status_code < 500 else 503)
    if resp.status_code == 204 or not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        return {}
