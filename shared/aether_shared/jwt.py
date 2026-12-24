"""JWT helpers shared by Django (issuer) and FastAPI (validator).

Token types:
  access      — short-lived API token (claims: sub, sid, fam, typ, jti)
  refresh     — rotating refresh token (claims: sub, sid, fam, typ, jti)
  challenge   — 2FA challenge issued after password verification (claims: sub, typ)
  impersonate — platform-admin impersonation access token (claims: sub, act, typ)

Refresh rotation with reuse detection is implemented against the
``user_sessions`` table (see apps/accounts/services.py).

Signing-key rotation: every access/refresh token carries a ``kid`` header.
Issuers resolve the active key via ``kid_resolver`` (Django: the
``dev_jwt_keys`` table; engine: the mirrored SQLAlchemy table). Verification
looks the ``kid`` up through the same resolver and falls back to the static
``JWT_SECRET``/``SECRET_KEY`` for tokens issued before keys existed, so
rotation is seamless and revoking a kid kills every token signed by it.
"""
from __future__ import annotations

import os
import secrets
import time
import uuid
from typing import Any, Callable

import jwt

_ALG = "HS256"
_SECRET: str | None = None
_KID_RESOLVER: Callable[[str], str | None] | None = None


def _fallback_secret() -> str:
    """Same resolution chain on both sides of the wire:

    JWT_SECRET → SECRET_KEY → BOOTSTRAP_SECRET_KEY → BOOTSTRAP_JWT_SECRET.
    (The bootstrap store seeds the BOOTSTRAP_* names; Django settings.py
    aliases them, and the engine reads the same file — see altcha.secret().)
    """
    for name in ("JWT_SECRET", "SECRET_KEY", "BOOTSTRAP_SECRET_KEY", "BOOTSTRAP_JWT_SECRET"):
        value = os.environ.get(name)
        if value:
            return value
    # deterministic bootstrap file fallback (same as aether_shared.altcha)
    try:
        from aether_shared.bootstrap_store import load_bootstrap

        load_bootstrap(apply_to_environ=True)
    except Exception:
        pass
    for name in ("JWT_SECRET", "SECRET_KEY", "BOOTSTRAP_SECRET_KEY", "BOOTSTRAP_JWT_SECRET"):
        value = os.environ.get(name)
        if value:
            return value
    raise RuntimeError(
        "No JWT signing secret available: set JWT_SECRET (or bootstrap the store)."
    )


def _secret() -> str:
    global _SECRET
    if _SECRET is None:
        _SECRET = _fallback_secret()
    return _SECRET


def set_secret_for_tests(secret: str) -> None:  # pragma: no cover - test hook
    global _SECRET
    _SECRET = secret


def set_kid_resolver(resolver: Callable[[str], str | None] | None) -> None:
    """Install the kid→secret resolver for this process (issuer or validator)."""
    global _KID_RESOLVER
    _KID_RESOLVER = resolver


def _resolve_kid(kid: str) -> str | None:
    """Secret for a kid, or None when unknown. Never raises to the caller."""
    if _KID_RESOLVER is None:
        return None
    try:
        return _KID_RESOLVER(kid)
    except Exception:
        return None


def issue_token(
    *,
    typ: str,
    sub: str,
    ttl_seconds: int,
    sid: str | None = None,
    fam: str | None = None,
    act: str | None = None,
    extra: dict[str, Any] | None = None,
    signing_secret: str | None = None,
    kid: str | None = None,
) -> str:
    """Issue a signed token. ``iat``/``exp`` are computed from now (UTC epoch).

    ``signing_secret``/``kid`` — set both to sign with a rotated key. When
    omitted the static fallback secret signs the token (pre-rotation behaviour).
    """
    now = int(time.time())
    claims: dict[str, Any] = {
        "typ": typ,
        "sub": sub,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": uuid.uuid4().hex,
    }
    if sid is not None:
        claims["sid"] = sid
    if fam is not None:
        claims["fam"] = fam
    if act is not None:  # impersonation: the acting (admin) user id
        claims["act"] = act
    if extra:
        claims.update(extra)
    secret = signing_secret or _secret()
    headers = {"kid": kid} if kid else None
    return jwt.encode(claims, secret, algorithm=_ALG, headers=headers)


def decode_token(token: str, expected_typ: str | None = None, audience: str | None = None) -> dict[str, Any]:
    """Decode + verify a token. Raises jwt exceptions on invalid/expired.

    ``audience`` — pass the expected aud claim to verify it (control plane
    tokens carry aud="ctl"). Tokens without an aud claim decode fine either
    way; tokens WITH aud only decode when the matching audience is given
    (PyJWT semantics), which is exactly the isolation we want.

    kid handling: a token with a ``kid`` header is verified against the key
    returned by the installed resolver; unknown kids are rejected outright.
    Tokens without a kid verify against the static secret (legacy/fallback)."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise
    kid = header.get("kid") if isinstance(header, dict) else None
    if kid:
        secret = _resolve_kid(str(kid))
        if not secret:
            raise jwt.InvalidTokenError("unknown kid")
    else:
        secret = _secret()
    if audience is not None:
        claims = jwt.decode(token, secret, algorithms=[_ALG], audience=audience)
    else:
        claims = jwt.decode(token, secret, algorithms=[_ALG], options={"verify_aud": False})
    if expected_typ and claims.get("typ") != expected_typ:
        raise jwt.InvalidTokenError(f"expected typ={expected_typ}")
    return claims


def new_family_id() -> str:
    return uuid.uuid4().hex


def new_jti() -> str:
    return secrets.token_urlsafe(24)
