"""Nango — OAuth connection infrastructure for external integrations.

When Nango is configured (NANGO_HOST + NANGO_SECRET_KEY), OAuth connect /
refresh / revoke for the supported providers is delegated to Nango:

  * the frontend opens Nango Connect with a short-lived session token
    minted by ``create_session_token()`` (one session per AetherSchedule
    user, so connections always belong to the right account);
  * Nango notifies us via a signed webhook (``NANGO_WEBHOOK_SECRET``) after
    every auth action and we pull the full connection record from the Nango
    API (``get_connection``) — we never trust webhook payloads for secrets;
  * tokens for Nango-sourced accounts are fetched on demand through
    ``account_access_token()`` which caches them in the same encrypted
    ``*_enc`` columns used by direct OAuth accounts.

When Nango is NOT configured the existing direct OAuth flow
(core/integrations/providers.py) is used unchanged. Nothing is faked: every
Nango call is a real HTTP call to the configured Nango instance.

Docs: https://docs.nango.dev
API base: NANGO_HOST (e.g. https://api.nango.dev for Nango Cloud).
"""
from __future__ import annotations

import os

import httpx

from core.api import ApiError
from core.crypto import decrypt_secret, encrypt_secret
from core.integrations.providers import IntegrationError

# Providers AetherSchedule can connect through Nango. They map 1:1 onto the
# Nango integration (provider config) keys you create in the Nango dashboard.
NANGO_PROVIDERS = ("google", "microsoft", "zoom", "hubspot", "salesforce", "slack", "notion")


class NangoError(ApiError):
    def __init__(self, message: str, status: int = 502):
        super().__init__(status, "nango_error", message)


def nango_host() -> str:
    return (os.environ.get("NANGO_HOST") or "").rstrip("/")


def nango_secret() -> str:
    return os.environ.get("NANGO_SECRET_KEY") or ""


def is_configured() -> bool:
    return bool(nango_host()) and bool(nango_secret())


def _headers() -> dict:
    return {"Authorization": f"Bearer {nango_secret()}"}


def _url(path: str) -> str:
    return f"{nango_host()}{path}"


def _request(method: str, path: str, *, json_body=None, params=None) -> dict | list:
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.request(method, _url(path), headers=_headers(),
                                  json=json_body, params=params)
    except httpx.HTTPError as exc:
        raise NangoError(f"Nango unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise NangoError(f"Nango {method} {path} -> {resp.status_code}: {resp.text[:200]}",
                         status=502 if resp.status_code < 500 else 503)
    if resp.status_code == 204 or not resp.content:
        return {}
    try:
        return resp.json()
    except ValueError:
        return {}


# ---------------------------------------------------------------------------
# session tokens + connection management
# ---------------------------------------------------------------------------


def create_session_token(end_user_id: str, email: str, display_name: str = "", org_id: str = "") -> dict:
    """Mint a Nango Connect session scoped to one AetherSchedule user.

    Returns {session_token, host} — the frontend passes them to the Nango
    Connect widget so every connection created from this session is owned by
    this AetherSchedule user (end_user). Requires Nango >= 0.40.
    """
    if not is_configured():
        raise NangoError("Nango is not configured (NANGO_HOST / NANGO_SECRET_KEY missing).", status=503)
    payload = {
        "end_user": {"endUserUserId": end_user_id, "email": email},
        "allowed_integrations": list(NANGO_PROVIDERS),
    }
    if display_name:
        payload["end_user"]["displayName"] = display_name
    if org_id:
        payload["organization"] = {"organizationId": org_id}
    try:
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(_url("/session"), headers=_headers(), json=payload)
    except httpx.HTTPError as exc:
        raise NangoError(f"Nango unreachable: {exc}") from exc
    if resp.status_code >= 400:
        raise NangoError(f"Nango session token request failed ({resp.status_code}): {resp.text[:200]}")
    token = (resp.json() or {}).get("data", {}).get("token") or ""
    if not token:
        raise NangoError("Nango session token response missing token field.")
    return {"session_token": token, "host": nango_host()}


def get_connection(provider: str, connection_id: str) -> dict:
    """Fetch a full connection record (credentials + metadata) from Nango."""
    data = _request("GET", f"/connection/{connection_id}", params={"provider_config_key": provider})
    rec = data.get("record", data) if isinstance(data, dict) else data
    if not rec:
        raise NangoError(f"Nango connection {connection_id} not found.", status=404)
    return rec


def delete_connection(provider: str, connection_id: str) -> None:
    _request("DELETE", f"/connection/{connection_id}", params={"provider_config_key": provider})


def refresh_connection(provider: str, connection_id: str, refresh_token: str) -> dict:
    """Explicitly ask Nango to fetch/refresh the token for a connection.

    Returns the updated connection record. Nango normally auto-refreshes;
    this is used when our cached copy reports an expired token.
    """
    return _request("POST", f"/connection/{connection_id}/refresh", params={"provider_config_key": provider})


# ---------------------------------------------------------------------------
# ConnectedAccount bridge
# ---------------------------------------------------------------------------


def apply_connection(account, connection: dict) -> list[str]:
    """Copy a Nango connection record into a ConnectedAccount.

    Secrets are stored encrypted in the same *_enc columns as direct OAuth
    accounts. Returns the granted scopes.
    """
    cred = connection.get("credentials") or {}
    oauth = cred.get("oauth") or cred.get("app") or {}
    access = oauth.get("access_token") or cred.get("api_key") or ""
    refresh = oauth.get("refresh_token") or ""
    account.source = "nango"
    account.nango_connection_id = str(connection.get("connection_id") or account.nango_connection_id or "")
    if access:
        account.access_token_enc = encrypt_secret(access)
    if refresh:
        account.refresh_token_enc = encrypt_secret(refresh)
    expires = oauth.get("expires_at")
    if expires:
        try:
            from datetime import datetime

            account.token_expires_at = datetime.fromtimestamp(float(expires), tz=None) if float(expires) < 1e12 \
                else datetime.fromtimestamp(float(expires) / 1000.0, tz=None)
        except (TypeError, ValueError):
            pass
    scopes = connection.get("metadata", {}).get("scopes") or oauth.get("scope") or []
    if isinstance(scopes, str):
        scopes = scopes.replace(",", " ").split()
    account.scopes = list(scopes)
    account.status = "connected"
    account.last_refresh_error = ""
    return account.scopes


def account_access_token(account) -> str | None:
    """Access token for a ConnectedAccount, whichever way it was connected.

    Direct accounts: decrypt the encrypted cache (refreshed by the Celery
    token-rotation sweep). Nango-sourced accounts: ask the Nango API for the
    current credentials (Nango handles provider token refresh) and re-cache
    them locally.
    """
    if getattr(account, "source", "direct") != "nango":
        return decrypt_secret(account.access_token_enc)
    if not is_configured():
        return decrypt_secret(account.access_token_enc)
    try:
        connection = get_connection(account.provider, account.nango_connection_id)
    except (NangoError, IntegrationError):
        # fall back to the last cached token rather than failing outright
        return decrypt_secret(account.access_token_enc)
    cred = connection.get("credentials") or {}
    oauth = cred.get("oauth") or cred.get("app") or {}
    access = oauth.get("access_token") or cred.get("api_key") or ""
    if access:
        if access != decrypt_secret(account.access_token_enc):
            account.access_token_enc = encrypt_secret(access)
            refresh = oauth.get("refresh_token") or ""
            if refresh:
                account.refresh_token_enc = encrypt_secret(refresh)
            account.status = "connected"
            account.last_refresh_error = ""
            account.save(update_fields=["access_token_enc", "refresh_token_enc", "status",
                                        "last_refresh_error", "updated_at"])
        return access
    return decrypt_secret(account.access_token_enc)
