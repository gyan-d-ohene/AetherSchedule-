"""Auth dependencies. FastAPI validates Django-issued JWTs and org memberships
via the shared tables — it never re-implements auth logic.

Also hosts the engine's JWT kid resolver (dev_jwt_keys mirror, 60s cache) and
the calendar-access authorization helpers shared by slots / resources /
recommendations routers."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import jwt as pyjwt
from fastapi import Depends, Header, HTTPException, Request, status

import aether_shared.jwt as shared_jwt
from app.config import get_settings
from app.db import get_session_factory

log = logging.getLogger("aether.auth")

# Availability read scope for API keys (calendar free/busy style reads).
SCOPE_READ_AVAILABILITY = "read:availability"


@dataclass
class AuthCtx:
    kind: str                    # user | api_key | guest
    user_id: str | None = None
    session_id: str | None = None
    typ: str = "access"
    impersonated_by: str | None = None
    api_key_id: str | None = None
    org_id: str | None = None
    scopes: list[str] | None = None

    @property
    def is_platform_admin(self) -> bool:
        if self.kind != "user" or not self.user_id:
            return False
        from sqlalchemy import select

        from aether_shared.tables import users

        with get_session_factory()() as s:
            row = s.execute(
                select(users.c.is_platform_admin).where(
                    users.c.id == self.user_id, users.c.is_active.is_(True)
                )
            ).scalar()
        return bool(row)


# --- JWT kid resolver ---------------------------------------------------------

_KID_CACHE_TTL_SECONDS = 60.0
_kid_cache: dict[str, tuple[float, str | None]] = {}


def engine_kid_resolver(kid: str) -> str | None:
    """kid → signing secret from the dev_jwt_keys mirror (cached 60s).

    private_enc holds the Fernet-encrypted key material. When no FERNET_KEY is
    configured, runtime_config decryption raises RuntimeError — swallowed here
    and reported as None, so tokens signed by that kid fail verification
    (fail-closed) instead of crashing the request; tokens WITHOUT a kid keep
    verifying against the static secret chain in aether_shared.jwt. Unknown
    and retired kids also resolve None."""
    now = time.monotonic()
    cached = _kid_cache.get(kid)
    if cached and now - cached[0] < _KID_CACHE_TTL_SECONDS:
        return cached[1]
    secret: str | None = None
    try:
        from aether_shared.runtime_config import decrypt_secret
        from aether_shared.tables import dev_jwt_keys
        from sqlalchemy import select

        with get_session_factory()() as s:
            row = s.execute(
                select(dev_jwt_keys.c.private_enc).where(
                    dev_jwt_keys.c.kid == kid,
                    dev_jwt_keys.c.status == "active",
                )
            ).first()
        if row and row[0]:
            token = bytes(row[0]).decode("utf-8")
            secret = decrypt_secret(token)
    except RuntimeError as exc:
        log.warning("kid resolver: key material unavailable for kid=%s (%s)", kid, exc)
        secret = None
    except Exception as exc:  # noqa: BLE001 — resolver must never break auth hard
        log.warning("kid resolver failed for kid=%s: %s", kid, type(exc).__name__)
        secret = None
    _kid_cache[kid] = (now, secret)
    return secret


def register_kid_resolver() -> None:
    """Install the engine kid resolver once (called at app import/startup)."""
    shared_jwt.set_kid_resolver(engine_kid_resolver)


def resolve_bearer(raw: str) -> AuthCtx:
    settings = get_settings()
    try:
        claims = shared_jwt.decode_token(raw)
    except pyjwt.PyJWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail=f"invalid token: {exc}") from exc
    typ = claims.get("typ")
    if typ not in ("access", "impersonate"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="wrong token type")
    return AuthCtx(
        kind="user",
        user_id=claims.get("sub"),
        session_id=claims.get("sid"),
        typ=typ,
        impersonated_by=claims.get("act") if typ == "impersonate" else None,
    )


def resolve_api_key(raw: str) -> AuthCtx:
    from aether_shared.utils import constant_time_eq, hash_token, utcnow

    from sqlalchemy import select

    from aether_shared.tables import api_keys

    prefix, _, secret = raw.partition(".")
    if not prefix or not secret:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="malformed API key")
    s = get_session_factory()()
    try:
        row = s.execute(
            select(api_keys).where(api_keys.c.key_prefix == prefix, api_keys.c.revoked_at.is_(None))
        ).mappings().first()
        if not row or not constant_time_eq(row["key_hash"], hash_token(raw)):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="invalid API key")
        if row["expires_at"] and row["expires_at"].timestamp() < utcnow().timestamp():
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="API key expired")
        # last_used_at must SURVIVE the request: commit explicitly (the
        # session context manager alone would roll the write back)
        s.execute(
            api_keys.update().where(api_keys.c.id == row["id"]).values(last_used_at=utcnow())
        )
        s.commit()
    finally:
        s.close()
    return AuthCtx(kind="api_key", api_key_id=str(row["id"]), org_id=str(row["org_id"]), scopes=list(row["scopes"] or []))


def _bearer_token(authorization: str | None) -> str | None:
    """Case-insensitive Bearer scheme ("bearer x", "Bearer x" both accepted)."""
    if authorization and authorization[:7].lower() == "bearer ":
        return authorization[7:].strip()
    return None


def auth_user(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> AuthCtx:
    """Bearer JWT (or X-API-Key) required."""
    token = _bearer_token(authorization)
    if token:
        ctx = resolve_bearer(token)
        # session liveness check (refresh chain may have been revoked)
        if ctx.user_id and ctx.typ == "access":
            _assert_session_alive(ctx)
        return ctx
    if x_api_key:
        return resolve_api_key(x_api_key)
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


def optional_user(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> AuthCtx | None:
    token = _bearer_token(authorization)
    if token:
        try:
            return resolve_bearer(token)
        except HTTPException:
            return None
    if x_api_key:
        try:
            return resolve_api_key(x_api_key)
        except HTTPException:
            return None
    return None


def _assert_session_alive(ctx: AuthCtx) -> None:
    if not ctx.user_id or not ctx.session_id:
        return
    from sqlalchemy import select

    from aether_shared.tables import user_sessions

    with get_session_factory()() as s:
        row = s.execute(
            select(user_sessions.c.id).where(
                user_sessions.c.id == ctx.session_id,
                user_sessions.c.revoked_at.is_(None),
            )
        ).scalar()
        if row is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="session revoked")


def auth_user_strict(request: Request, ctx: AuthCtx = Depends(auth_user)) -> AuthCtx:
    """Only user JWTs (no API keys) for host-side mutations."""
    if ctx.kind != "user":
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="User session required")
    return ctx


def platform_admin(ctx: AuthCtx = Depends(auth_user_strict)) -> AuthCtx:
    if not ctx.is_platform_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Platform admin required")
    return ctx


def require_scope(ctx: AuthCtx, scope: str) -> bool:
    """Scope gate for API-key principals (user JWTs hold full authority).

    Returns True when the context may act with `scope`; raises 403 for API
    keys that lack it. Routers call this before honoring an api_key ctx."""
    if ctx.kind != "api_key":
        return True
    if scope in (ctx.scopes or []):
        return True
    raise HTTPException(status.HTTP_403_FORBIDDEN, detail=f"API key missing required scope: {scope}")


def _user_is_org_member(user_id: str, org_id: str) -> bool:
    from sqlalchemy import select

    from aether_shared.tables import memberships

    with get_session_factory()() as s:
        row = s.execute(
            select(memberships.c.id).where(
                memberships.c.org_id == org_id,
                memberships.c.user_id == user_id,
                memberships.c.status == "active",
            )
        ).first()
    return row is not None


def authorize_org_access(ctx: AuthCtx, org_id: str) -> None:
    """May this principal read/write inside `org_id`?
    user JWT: active membership in the org or platform admin.
    API key: the key must belong to that org. Everything else → 401/403."""
    if ctx is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    if ctx.kind == "user":
        if ctx.is_platform_admin or (ctx.user_id and _user_is_org_member(ctx.user_id, org_id)):
            return
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not a member of this organization.")
    if ctx.kind == "api_key":
        require_scope(ctx, SCOPE_READ_AVAILABILITY)
        if ctx.org_id == str(org_id):
            return
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="API key belongs to a different organization.")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


def authorize_calendar_access(ctx: AuthCtx, host_user_id: str) -> None:
    """May this principal see the free/busy calendar of `host_user_id`?

    user JWT: the host themselves, an active org membership shared with the
    host, or platform admin.
    API key: `read:availability` scope AND the host is a member of the key's
    org (the key's org 'owns' the host calendar).
    Anything else → 401/403."""
    if ctx is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Authentication required")
    host_id = str(host_user_id)
    if ctx.kind == "user":
        if ctx.is_platform_admin:
            return
        if ctx.user_id and str(ctx.user_id) == host_id:
            return
        if ctx.user_id and _user_shares_org(ctx.user_id, host_id):
            return
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Not allowed to view this calendar.")
    if ctx.kind == "api_key":
        require_scope(ctx, SCOPE_READ_AVAILABILITY)
        if ctx.org_id and _user_is_org_member(host_id, ctx.org_id):
            return
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="API key does not own this host calendar.")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Authentication required")


def _user_shares_org(user_a: str, user_b: str) -> bool:
    from sqlalchemy import and_, select

    from aether_shared.tables import memberships

    m1 = memberships.alias("m1")
    m2 = memberships.alias("m2")
    with get_session_factory()() as s:
        row = s.execute(
            select(m1.c.org_id)
            .join(m2, and_(m2.c.org_id == m1.c.org_id, m2.c.user_id == user_b))
            .where(
                m1.c.user_id == user_a,
                m1.c.status == "active",
                m2.c.status == "active",
            )
        ).first()
    return row is not None


def verify_management_token(token: str) -> str | None:
    """Guest booking-management tokens are signed with Django's SECRET_KEY."""
    from aether_shared.utils import verify_payload

    payload = verify_payload(token, get_settings().secret_key)
    if not payload:
        return None
    if payload.get("exp") and int(payload["exp"]) < int(time.time()):
        return None
    return payload.get("b")
