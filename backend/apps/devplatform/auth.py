"""Developer credential resolution (feature 2-4, 21-24).

Accepted credentials on /api/v1/dev/*:
  1. Secret API keys      — `Authorization: Bearer sk_live_<hex>.<secret>`
                             or X-API-Key (legacy `aeth_<hex>.<secret>` keys
                             continue to work, treated as live secret keys).
  2. MCP connector tokens — `Authorization: Bearer amcp_<hex>.<secret>`
                             (per-connection, instantly revocable).
  3. OAuth access tokens  — `Authorization: Bearer aoat_<hex>.<secret>`.
  4. Publishable keys     — `pk_live_*` / `pk_test_*`: ONLY valid on the
                             widget/booking-page endpoints; they can never
                             authenticate secret API calls.

Every resolution returns a DevContext carrying the org, the resolved
credential row, the effective mode (live|test), the developer plan and the
scope set. Hashes only in logs; raw secrets never leave this module.
"""
from __future__ import annotations

import ipaddress
import secrets
from dataclasses import dataclass, field

from django.http import HttpRequest

from aether_shared.utils import constant_time_eq, hash_token, utcnow

from apps.devplatform.errors import error_payload
from apps.devplatform.plans import get_plan, normalize_plan_slug, resolve_dev_plan_slug
from apps.devplatform.scopes import scope_allows as _scope_allows

SECRET_KEY_PREFIXES = ("sk_live_", "sk_test_")
PUBLISHABLE_PREFIXES = ("pk_live_", "pk_test_")
CONNECTOR_PREFIX = "amcp_"
OAUTH_PREFIX = "aoat_"


class DevAuthError(Exception):
    """Raised inside credential resolution; converted to a JSON error response."""

    def __init__(self, code: str, message: str | None = None, details=None):
        self.code = code
        self.payload = error_payload(code, message, details)
        super().__init__(code)


@dataclass
class DevContext:
    org: object                       # orgs.Organization
    mode: str = "live"                # live | test
    plan_slug: str = "standard"
    plan: dict = field(default_factory=dict)
    scopes: list[str] = field(default_factory=list)
    actor: str = "api_key"            # api_key | oauth | connector | publishable
    key_id: str | None = None
    token_id: str | None = None
    connector_id: str | None = None
    oauth_app_id: str | None = None
    key_row: object | None = None     # platform.ApiKey row (api_key actor)
    connector_row: object | None = None
    oauth_row: object | None = None
    request_id: str = ""
    degraded: bool = False            # set by enforcement on soft-degrade

    def scope_allows(self, required: str) -> bool:
        return _scope_allows(self.scopes, required)

    def has_mode(self, mode: str) -> bool:
        return self.mode == mode


def _bearer_raw(request: HttpRequest) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()
    api_key = request.headers.get("X-API-Key", "")
    return api_key.strip() or None


def client_ip(request: HttpRequest) -> str:
    """Proxy-aware client IP (4.1).

    The previous implementation trusted the FIRST X-Forwarded-For hop, which
    is attacker-controlled on any direct-to-service request — a spoofed header
    could bypass a per-key IP allowlist. This now delegates to
    aether_shared.net.client_ip: X-Real-IP (set by nginx from the socket
    peer) first, then the LAST trusted XFF hop only when AETHER_TRUST_XFF is
    enabled — the exact policy rate limiting and audit logging already use."""
    from aether_shared.net import client_ip as shared_client_ip

    return shared_client_ip(request)


def _ip_allowed(allowlist: list[str], ip: str) -> bool:
    if not allowlist:
        return True
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for entry in allowlist:
        try:
            if "/" in str(entry):
                if addr in ipaddress.ip_network(str(entry), strict=False):
                    return True
            elif addr == ipaddress.ip_address(str(entry)):
                return True
        except ValueError:
            continue
    return False


def _load_api_key(raw: str):
    from apps.platform.models import ApiKey

    if "." not in raw:
        return None, None
    prefix, secret = raw.split(".", 1)
    row = ApiKey.objects.select_related("org").filter(key_prefix=prefix, revoked_at__isnull=True).first()
    if not row:
        return None, None
    if row.expires_at and row.expires_at.timestamp() < utcnow().timestamp():
        raise DevAuthError("key_expired")
    if not constant_time_eq(row.key_hash, hash_token(raw)):
        return None, None
    # Follow rotation chains: a rotated key resolves to its successor.
    hops = 0
    while getattr(row, "rotated_to_id", None) and hops < 5:
        nxt = ApiKey.objects.filter(id=row.rotated_to_id, revoked_at__isnull=True).first()
        if not nxt:
            raise DevAuthError("invalid_api_key", "This key was rotated and its successor is no longer active.")
        row = nxt
        hops += 1
    _touch_last_used(row)
    return row, row.org


def _touch_last_used(row) -> None:
    last = getattr(row, "last_used_at", None)
    if last is None or (utcnow().timestamp() - last.timestamp()) > 60:
        type(row).objects.filter(id=row.id).update(last_used_at=utcnow())


def _load_connector(raw: str):
    from apps.devplatform.models import McpConnector

    if "." not in raw:
        return None, None
    prefix, secret = raw.split(".", 1)
    row = McpConnector.objects.select_related("org").filter(token_prefix=prefix, status="active").first()
    if not row or not constant_time_eq(row.token_hash, hash_token(raw)):
        return None, None
    _touch_last_used(row)
    return row, row.org


def _load_oauth_token(raw: str):
    from apps.devplatform.models import OAuthAccessToken

    if "." not in raw:
        return None, None
    prefix, secret = raw.split(".", 1)
    row = OAuthAccessToken.objects.select_related("org", "application").filter(token_prefix=prefix).first()
    if not row or not constant_time_eq(row.token_hash, hash_token(raw)):
        return None, None
    if row.expires_at and row.expires_at.timestamp() < utcnow().timestamp():
        raise DevAuthError("unauthorized", "OAuth access token expired.")
    if row.revoked_at:
        raise DevAuthError("unauthorized", "OAuth access token revoked.")
    _touch_last_used(row)
    return row, row.org


def resolve_dev_context(request: HttpRequest) -> DevContext:
    """Resolve any supported developer credential into a DevContext.
    Raises DevAuthError on failure; returns None never."""
    raw = _bearer_raw(request)
    if not raw:
        raise DevAuthError("unauthorized")

    org = None
    if raw.startswith(SECRET_KEY_PREFIXES) or raw.startswith("aeth_"):
        key_row, org = _load_api_key(raw)
        if key_row is None:
            raise DevAuthError("invalid_api_key")
        kind = getattr(key_row, "kind", "secret") or "secret"
        if kind == "publishable":
            raise DevAuthError("key_mode_mismatch")
        mode = getattr(key_row, "mode", "live") or "live"
        ip = client_ip(request)
        allowlist = getattr(key_row, "ip_allowlist", None) or []
        if not _ip_allowed(allowlist, ip):
            raise DevAuthError("ip_not_allowed", details={"ip": ip})
        plan_slug = normalize_plan_slug(getattr(key_row, "dev_plan", None) or resolve_dev_plan_slug(org))
        if getattr(key_row, "is_trial", False) and getattr(key_row, "trial_until", None):
            if key_row.trial_until.timestamp() < utcnow().timestamp():
                plan_slug = "standard"  # expired trial returns to the default access profile
        ctx = DevContext(
            org=org, mode=mode, plan_slug=plan_slug, plan=get_plan(plan_slug),
            scopes=list(key_row.scopes or []), actor="api_key",
            key_id=str(key_row.id), key_row=key_row,
        )
        return ctx

    if raw.startswith(CONNECTOR_PREFIX):
        conn_row, org = _load_connector(raw)
        if conn_row is None:
            raise DevAuthError("invalid_api_key", "Unknown or revoked connector token.")
        plan_slug = resolve_dev_plan_slug(org)
        ctx = DevContext(
            org=org, mode=conn_row.mode, plan_slug=plan_slug, plan=get_plan(plan_slug),
            scopes=list(conn_row.scopes or []), actor="connector",
            connector_id=str(conn_row.id), connector_row=conn_row,
        )
        return ctx

    if raw.startswith(OAUTH_PREFIX):
        tok_row, org = _load_oauth_token(raw)
        if tok_row is None:
            raise DevAuthError("unauthorized", "Invalid OAuth access token.")
        plan_slug = resolve_dev_plan_slug(org)
        ctx = DevContext(
            org=org, mode=tok_row.mode, plan_slug=plan_slug, plan=get_plan(plan_slug),
            scopes=list(tok_row.scopes or []), actor="oauth",
            token_id=str(tok_row.id), oauth_app_id=str(tok_row.application_id) if tok_row.application_id else None,
            oauth_row=tok_row,
        )
        return ctx

    if raw.startswith(PUBLISHABLE_PREFIXES):
        # Publishable keys authenticate ONLY the embedded widget endpoints.
        from apps.platform.models import ApiKey

        prefix, secret = raw.split(".", 1) if "." in raw else (raw, "")
        row = ApiKey.objects.select_related("org").filter(key_prefix=prefix, revoked_at__isnull=True).first()
        if not row or not secret or not constant_time_eq(row.key_hash, hash_token(raw)):
            raise DevAuthError("invalid_api_key")
        ctx = DevContext(
            org=row.org, mode=getattr(row, "mode", "live") or "live",
            plan_slug=resolve_dev_plan_slug(row.org), plan=get_plan(resolve_dev_plan_slug(row.org)),
            scopes=["read:event_types", "read:availability"], actor="publishable",
            key_id=str(row.id), key_row=row,
        )
        ctx.publishable = True  # type: ignore[attr-defined]
        return ctx

    raise DevAuthError("invalid_api_key", "Unrecognized credential format.")


def new_secret_key_pair(mode: str) -> tuple[str, str, str]:
    """Returns (prefix, raw_full_key, display_hint). Format: <prefix><hex8>.<secret>."""
    body = secrets.token_hex(4)
    secret = secrets.token_urlsafe(24)
    prefix = f"sk_{mode}_{body}"
    return prefix, f"{prefix}.{secret}", f"sk_{mode}_{body[:4]}…"


def new_publishable_key_pair(mode: str) -> tuple[str, str]:
    body = secrets.token_hex(4)
    secret = secrets.token_urlsafe(18)
    prefix = f"pk_{mode}_{body}"
    return prefix, f"{prefix}.{secret}"
