"""Authentication resolution for API requests.

Three credential kinds:
  1. Bearer JWT (access / impersonate) — issued by accounts services.
  2. X-API-Key: "aeth_<prefix>.<secret>" — org-scoped API keys.
  3. Guest signed tokens — resolved per-view via core.securetokens.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import jwt as pyjwt
from django.conf import settings
from django.core.cache import cache

import aether_shared.jwt as shared_jwt
from aether_shared.utils import utcnow


@dataclass
class AuthContext:
    kind: str                       # "user" | "api_key"
    user_id: str | None = None
    session_id: str | None = None
    family_id: str | None = None
    typ: str = "access"
    impersonated_by: str | None = None
    api_key_id: str | None = None
    org_id: str | None = None       # api key owner org
    scopes: list[str] = field(default_factory=list)

    @property
    def is_platform_admin(self) -> bool:
        if self.kind != "user":
            return False
        from apps.accounts.models import User

        return User.objects.filter(id=self.user_id, is_platform_admin=True, is_active=True).exists()


def resolve_auth(request) -> AuthContext | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return _resolve_bearer(header[7:].strip())
    api_key = request.headers.get("X-API-Key", "")
    if api_key:
        return _resolve_api_key(api_key)
    return None


def _resolve_bearer(raw: str) -> AuthContext | None:
    try:
        claims = shared_jwt.decode_token(raw)
    except pyjwt.PyJWTError:
        return None
    typ = claims.get("typ")
    control_plane = getattr(settings, "CONTROL_PLANE", False)
    if control_plane:
        # control server: ONLY operator control tokens (typ=ctl, aud=ctl).
        # Public access/refresh/impersonate/challenge tokens are worthless here.
        if typ != "ctl" or claims.get("aud") != "ctl":
            return None
        user = _ctl_user_ok(claims.get("sub"))
        if user is None:
            return None
        sid = claims.get("sid")
        session = None
        if sid:
            from apps.accounts.models import UserSession

            session = UserSession.objects.filter(id=sid, user_id=user.id, revoked_at__isnull=True).first()
            if not session:
                return None
            UserSession.objects.filter(id=sid).update(last_seen_at=utcnow())
        else:
            return None
        return AuthContext(kind="user", user_id=str(user.id), session_id=sid, typ="ctl")
    if typ not in ("access", "impersonate"):
        # a control token never opens the public API
        return None
    from apps.accounts.models import User, UserSession

    user_id = claims.get("sub")
    if not user_id or not User.objects.filter(
        id=user_id, is_active=True, is_suspended=False
    ).exists():
        # suspended users lose API access immediately, not just at next login
        return None
    sid = claims.get("sid")
    if sid:
        if typ == "impersonate":
            # 4.1: impersonation tokens are bound to the ADMIN's (act) session,
            # not the target's — revoking the admin session kills impersonation.
            admin_id = claims.get("act")
            session = UserSession.objects.filter(id=sid, user_id=admin_id, revoked_at__isnull=True).first()
            if not session:
                return None  # admin session revoked/unknown — impersonation is dead
        else:
            session = UserSession.objects.filter(id=sid, user_id=user_id, revoked_at__isnull=True).first()
            if not session:
                return None  # revoked or unknown session — token is dead
        UserSession.objects.filter(id=sid).update(last_seen_at=utcnow())
    return AuthContext(
        kind="user",
        user_id=user_id,
        session_id=sid,
        family_id=claims.get("fam"),
        typ=typ,
        impersonated_by=claims.get("act") if typ == "impersonate" else None,
    )


def _ctl_user_ok(user_id):
    """Operators must be active, platform-admin and 2FA-confirmed."""
    from apps.accounts.models import User

    user = User.objects.filter(id=user_id).first()
    if not user or not user.is_active or user.is_suspended or not user.is_platform_admin:
        return None
    if not user.is_2fa_enabled or not user.twofa_confirmed_at:
        return None
    return user


def _resolve_api_key(raw: str) -> AuthContext | None:
    from aether_shared.utils import constant_time_eq, hash_token

    from apps.platform.models import ApiKey

    if "." not in raw:
        return None
    prefix, secret = raw.split(".", 1)
    row = ApiKey.objects.filter(key_prefix=prefix, revoked_at__isnull=True).select_related("org").first()
    if not row:
        return None
    if row.expires_at and row.expires_at.timestamp() < utcnow().timestamp():
        return None
    if not constant_time_eq(row.key_hash, hash_token(raw)):
        return None
    ApiKey.objects.filter(id=row.id).update(last_used_at=utcnow())
    return AuthContext(kind="api_key", api_key_id=str(row.id), org_id=str(row.org_id), scopes=list(row.scopes or []))


def jwt_secret() -> str:
    return settings.JWT_SECRET or settings.SECRET_KEY


# --- JWT signing-key rotation (kid) -----------------------------------------
# Active signing keys live in dev_jwt_keys (apps.devplatform.JwtSigningKey),
# Fernet-encrypted at rest. Tokens issued while a key is active carry its kid;
# verifiers (Django and the engine) resolve kids through this cached resolver.
# A revoked/retired kid therefore invalidates every token signed by it, while
# retired-but-not-revoked keys keep verifying outstanding tokens until TTL.

_KID_CACHE_KEY = "aether:jwt-kid:{kid}"
_KID_CACHE_TTL = 60


def _kid_secret(kid: str) -> str | None:
    cache_key = _KID_CACHE_KEY.format(kid=kid)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None  # cached "" means "unknown kid" (negative cache)
    from core.crypto import decrypt_secret

    try:
        from apps.devplatform.models import JwtSigningKey

        row = JwtSigningKey.objects.filter(kid=kid, status__in=("active", "retired")).first()
        if row is None:
            cache.set(cache_key, "", _KID_CACHE_TTL)
            return None
        secret = decrypt_secret(bytes(row.private_enc)) if row.private_enc else None
        if not secret:
            return None
        cache.set(cache_key, secret, _KID_CACHE_TTL)
        return secret
    except Exception:
        return None


def install_kid_resolver() -> None:
    shared_jwt.set_kid_resolver(_kid_secret)


def active_signing_key() -> tuple[str, str] | None:
    """(kid, secret) of the active signing key, or None to use the static secret."""
    cache_key = "aether:jwt-kid-active"
    cached = cache.get(cache_key)
    if cached:
        return cached  # (kid, secret)
    from core.crypto import decrypt_secret

    try:
        from apps.devplatform.models import JwtSigningKey

        row = (
            JwtSigningKey.objects.filter(status="active", algorithm="HS256")
            .order_by("-activated_at")
            .first()
        )
        if row is None:
            return None
        secret = decrypt_secret(bytes(row.private_enc)) if row.private_enc else None
        if not secret:
            return None
        cache.set(cache_key, (row.kid, secret), _KID_CACHE_TTL)
        return row.kid, secret
    except Exception:
        return None


def invalidate_kid_caches() -> None:
    cache.delete("aether:jwt-kid-active")


def issue_auth_token(**kwargs):
    """Issue an auth token signed by the active rotated key when available."""
    key = active_signing_key()
    if key:
        kid, secret = key
        return shared_jwt.issue_token(signing_secret=secret, kid=kid, **kwargs)
    return shared_jwt.issue_token(**kwargs)


install_kid_resolver()
