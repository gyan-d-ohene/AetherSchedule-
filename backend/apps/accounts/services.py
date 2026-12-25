"""Account services: registration, sessions with refresh rotation + reuse
detection, email verification, password recovery, TOTP 2FA, lockouts.

Login policies: every issued token (access, refresh, 2FA challenge) is bound
to its UserSession row (sid claim) and signed by the active rotated signing
key; org security policies (require_2fa, IP allowlist, session cap) are
enforced at the password gate and on new session families.
"""
from __future__ import annotations

import base64
import io
import ipaddress
import secrets
from datetime import timedelta
from pathlib import Path

import pyotp
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import transaction

import aether_shared.jwt as shared_jwt
from aether_shared.constants import (
    DEFAULT_ACCESS_TTL_MINUTES, DEFAULT_REFRESH_TTL_DAYS, DEFAULT_REMEMBER_REFRESH_TTL_DAYS,
)
from aether_shared.utils import hash_token, new_token, slugify, utcnow

from apps.accounts.models import AuthToken, User, UserLoginAttempt, UserSession
from core.audit import audit, security_event, user_event
from core.auth import issue_auth_token
from core.validators import ValidationError, validate_password


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def _fernet() -> Fernet | None:
    if not settings.FERNET_KEY:
        return None
    return Fernet(settings.FERNET_KEY.encode())


def _session_ttls(*, remember: bool = False) -> tuple[int, int]:
    """(access_ttl_seconds, refresh_ttl_days) from the runtime system settings.

    Single source shared by login and refresh rotation so both servers read
    the exact same TTLs (previously rotation read a static settings attribute
    the runtime setting could not influence)."""
    from apps.platform.services.settings_service import get_setting

    access_ttl = int(get_setting("access_ttl_minutes", DEFAULT_ACCESS_TTL_MINUTES)) * 60
    refresh_days = int(get_setting(
        "refresh_ttl_days",
        DEFAULT_REMEMBER_REFRESH_TTL_DAYS if remember else DEFAULT_REFRESH_TTL_DAYS,
    ))
    return access_ttl, refresh_days


def refresh_days_for_user(user) -> int:
    """Refresh-cookie TTL (days) for a user: the runtime refresh setting,
    capped by the smallest session_max_days across the user's active orgs."""
    _, refresh_days = _session_ttls()
    try:
        org_cap = _org_session_cap_days(user)
    except Exception:  # noqa: BLE001 — policy lookups must never break login
        org_cap = None
    if org_cap:
        refresh_days = min(refresh_days, int(org_cap))
    return max(1, int(refresh_days))


# --- registration ---------------------------------------------------------------

def _unique_public_slug(base: str) -> str:
    from django.db.models import Q

    candidate = slugify(base) or "member"
    while User.objects.filter(public_slug=candidate).exists():
        candidate = f"{slugify(base)}-{secrets.token_hex(2)}"
    return candidate


@transaction.atomic
def register_user(*, email: str, password: str, full_name: str,
                  tos_accepted: bool, privacy_accepted: bool, request=None,
                  language: str = "en", timezone_name: str = "UTC") -> tuple[User, str]:
    """Create the account and issue its verify-email token.

    Returns (user, raw_token) — exactly ONE token exists per registration and
    the caller sends the verification email with it (issuing a second token
    here would orphan the first link and can leave the account un-verifiable)."""
    from apps.platform.services.settings_service import get_setting

    if not get_setting("registration_open", True):
        raise AuthError(403, "registration_closed", "Registration is currently closed.")

    email = email.strip().lower()
    if User.objects.filter(email=email).exists():
        raise AuthError(409, "email_taken", "An account with this email already exists.")
    try:
        validate_password(password, email=email)
    except ValidationError as exc:
        raise AuthError(400, "weak_password", exc.message)
    if not tos_accepted or not privacy_accepted:
        raise AuthError(400, "terms_required", "Terms of Service and Privacy Policy must be accepted.")

    user = User.objects.create_user(
        email=email,
        password=password,
        full_name=full_name or "",
        language=language,
        timezone=timezone_name,
        tos_accepted_at=utcnow() if tos_accepted else None,
        privacy_accepted_at=utcnow() if privacy_accepted else None,
    )
    user.public_slug = _unique_public_slug(full_name or email.split("@")[0])
    user.save(update_fields=["public_slug"])

    verify_token = _issue_email_token(user, "verify_email")
    audit("auth.register", actor_id=str(user.id), target_type="user", target_id=str(user.id), request=request)

    if bool(get_setting("auto_create_personal_org", True)):
        _create_personal_org(user)
    return user, verify_token


def _create_personal_org(user: User) -> None:
    from apps.orgs.models import Membership, Organization
    from apps.orgs.services import unique_org_slug

    base = slugify(f"{user.full_name or user.email.split('@')[0]}")
    org = Organization.objects.create(
        name=f"{user.full_name or user.email.split('@')[0]}'s Workspace",
        slug=unique_org_slug(base),
        owner=user,
        default_timezone=user.timezone,
        default_locale=user.language,
        week_start=user.week_start,
    )
    Membership.objects.create(org=org, user=user, role="owner", status="active")
    _default_schedule(user, org)


def _default_schedule(user: User, org=None) -> None:
    import datetime as _dt

    from apps.scheduling.models import AvailabilityRule, AvailabilitySchedule

    sched = AvailabilitySchedule.objects.create(
        user=user, org=org, name="Working hours", timezone=user.timezone, is_default=True
    )
    for dow in range(5):  # Mon-Fri 9-5
        AvailabilityRule.objects.create(
            schedule=sched, day_of_week=dow,
            start_time=_dt.time(9, 0), end_time=_dt.time(17, 0),
        )


# --- email tokens ---------------------------------------------------------------

def _issue_email_token(user: User, purpose: str, ttl_hours: int = 48) -> str:
    raw = new_token(24)
    AuthToken.objects.create(
        user=user,
        purpose=purpose,
        token_hash=hash_token(raw),
        expires_at=utcnow() + timedelta(hours=ttl_hours),
    )
    return raw


def consume_email_token(raw: str, purpose: str) -> User:
    """Atomically claim a single-use email token (verify/reset).

    The claim is an UPDATE guarded on used_at IS NULL and unexpired: two
    concurrent consumers race on that row update and exactly one gets
    rows==1 — the check-then-act double-use window is gone."""
    row = AuthToken.objects.filter(token_hash=hash_token(raw), purpose=purpose).select_related("user").first()
    if not row:
        raise AuthError(400, "invalid_token", "This link is invalid or has expired.")
    claimed = AuthToken.objects.filter(
        id=row.id, purpose=purpose, used_at__isnull=True, expires_at__gt=utcnow(),
    ).update(used_at=utcnow())
    if claimed != 1:
        raise AuthError(400, "invalid_token", "This link is invalid or has expired.")
    return row.user


@transaction.atomic
def verify_email(raw_token: str, request=None) -> User:
    user = consume_email_token(raw_token, "verify_email")
    user.email_verified = True
    user.save(update_fields=["email_verified"])
    audit("auth.email_verified", actor_id=str(user.id), target_type="user", target_id=str(user.id), request=request)
    return user


def resend_verification(user: User, request=None) -> str:
    from core.ratelimit import rate_limit

    ok, _, retry = rate_limit(f"resend-verification:{user.id}", "5/3600")
    if not ok:
        raise AuthError(429, "rate_limited", f"Please wait {retry}s before requesting another email.")
    return _issue_email_token(user, "verify_email")


# --- sessions / JWT rotation -----------------------------------------------------

def issue_session(user: User, *, remember: bool = False, request=None) -> tuple[str, str, UserSession]:
    """Create a session family: access JWT + rotating refresh JWT.

    Both tokens are bound to the UserSession row (sid claim) and signed by the
    active rotated signing key, so every issued token is session-bound and
    revocable. The refresh TTL is min(runtime setting, smallest
    session_max_days across the user's active orgs).
    """
    # v3.0: re-verify the timezone SERVER-side on every login (device clock and
    # device-reported zone are hints only — see aether_shared.tz_truth).
    try:
        from apps.envcontrol.services import update_verified_timezone

        ip = _client_ip(request) if request else None
        hint = request.headers.get("X-Client-Timezone") if request else None
        if user.pk:
            update_verified_timezone(user, zone_hint=hint, ip=ip)
    except Exception:  # noqa: BLE001
        pass

    access_ttl, refresh_days = _session_ttls(remember=remember)
    org_cap = _org_session_cap_days(user)
    if org_cap:
        refresh_days = min(refresh_days, org_cap)
    family = shared_jwt.new_family_id()
    expires_at = utcnow() + timedelta(days=refresh_days)
    # session row needs the refresh hash — create it first with a unique
    # placeholder ("" would collide with any other in-flight login), then
    # persist the real hash once the refresh JWT exists
    session = UserSession.objects.create(
        user=user,
        family_id=family,
        refresh_token_hash=hash_token(shared_jwt.new_jti()),
        device=_device_name(request),
        user_agent=(request.META.get("HTTP_USER_AGENT", "")[:400] if request else ""),
        ip=_client_ip(request),
        expires_at=expires_at,
    )
    account_type = getattr(user, "account_type", "consumer")
    refresh = issue_auth_token(typ="refresh", sub=str(user.id), ttl_seconds=refresh_days * 86400,
                               sid=str(session.id), fam=family,
                               extra={"account_type": account_type})
    access = issue_auth_token(typ="access", sub=str(user.id), ttl_seconds=access_ttl,
                              sid=str(session.id), fam=family,
                              extra={"account_type": account_type})
    UserSession.objects.filter(id=session.id).update(refresh_token_hash=hash_token(refresh))
    return access, refresh, session


def rotate_session_tokens(session: UserSession, request=None) -> tuple[str, str]:
    """Mint a fresh (access, refresh) pair bound to the SAME session family.

    The refresh TTL preserves the family's absolute expiry (days left on the
    UserSession row). The stored refresh hash is replaced, so the previous
    refresh token no longer verifies — reuse detection applies as usual."""
    access_ttl, _days = _session_ttls()
    days_left = max(1, (session.expires_at - utcnow()).days + 1)
    account_type = getattr(session.user, "account_type", "consumer") if getattr(session, "user", None) else "consumer"
    if account_type == "consumer" and not getattr(session, "user", None):
        try:
            account_type = User.objects.filter(id=session.user_id).values_list("account_type", flat=True).first() or "consumer"
        except Exception:  # noqa: BLE001
            pass
    access = issue_auth_token(typ="access", sub=str(session.user_id), ttl_seconds=access_ttl,
                              sid=str(session.id), fam=str(session.family_id),
                              extra={"account_type": account_type})
    new_refresh = issue_auth_token(typ="refresh", sub=str(session.user_id), ttl_seconds=days_left * 86400,
                                   sid=str(session.id), fam=str(session.family_id),
                                   extra={"account_type": account_type})
    session.refresh_token_hash = hash_token(new_refresh)
    session.last_seen_at = utcnow()
    session.save(update_fields=["refresh_token_hash", "last_seen_at"])
    return access, new_refresh


def rotate_refresh(raw_refresh: str, request=None) -> tuple[str, str, User]:
    """Rotate: old refresh is revoked and replaced; reuse of a revoked token
    revokes the WHOLE family (reuse detection)."""
    try:
        claims = shared_jwt.decode_token(raw_refresh, expected_typ="refresh")
    except Exception:
        raise AuthError(401, "invalid_refresh", "Invalid refresh token.")
    session = UserSession.objects.filter(
        id=claims.get("sid"), user_id=claims.get("sub")
    ).select_related("user").first()
    if not session:
        raise AuthError(401, "invalid_refresh", "Session not found.")
    presented_hash = hash_token(raw_refresh)

    if session.revoked_at is not None or session.refresh_token_hash != presented_hash:
        # REUSE DETECTION: kill the entire family
        UserSession.objects.filter(family_id=session.family_id, revoked_at__isnull=True).update(revoked_at=utcnow())
        security_event(
            "refresh_reuse_detected",
            actor_id=str(session.user_id),
            metadata={"family_id": str(session.family_id)},
            request=request,
            severity="high",
        )
        raise AuthError(401, "refresh_reuse", "Refresh token reuse detected — all sessions revoked.")

    if session.expires_at < utcnow():
        raise AuthError(401, "refresh_expired", "Session expired.")

    user = session.user
    if not user.is_active or user.is_suspended:
        raise AuthError(403, "inactive", "Account is inactive.")

    access, new_refresh = rotate_session_tokens(session, request)
    return access, new_refresh, user


def revoke_session(session_id: str, user: User, request=None) -> None:
    n = UserSession.objects.filter(id=session_id, user_id=user).update(revoked_at=utcnow())
    if not n:
        raise AuthError(404, "not_found", "Session not found.")
    user_event(str(user.id), "auth.session_revoked", metadata={"session_id": session_id}, request=request)


def revoke_other_sessions(user: User, current_family: str | None, request=None) -> int:
    qs = UserSession.objects.filter(user=user, revoked_at__isnull=True)
    if current_family:
        qs = qs.exclude(family_id=current_family)
    n = qs.update(revoked_at=utcnow())
    user_event(str(user.id), "auth.session_revoked", metadata={"scope": "others", "count": n}, request=request)
    return n


def revoke_all_families(user_id: str) -> None:
    UserSession.objects.filter(user_id=user_id, revoked_at__isnull=True).update(revoked_at=utcnow())


# --- login ---------------------------------------------------------------------

def _client_ip(request) -> str | None:
    """Proxy-aware client IP (X-Real-IP from our edge; never the forged first
    XFF hop) — see aether_shared.net."""
    if not request:
        return None
    from aether_shared.net import client_ip

    return client_ip(request) or None


def _device_name(request) -> str:
    if not request:
        return "unknown"
    ua = request.META.get("HTTP_USER_AGENT", "").lower()
    if "iphone" in ua or "ipad" in ua:
        return "iOS"
    if "android" in ua:
        return "Android"
    if "mac" in ua:
        return "macOS"
    if "windows" in ua:
        return "Windows"
    if "linux" in ua:
        return "Linux"
    return "Web"


def record_login_attempt(email: str, success: bool, reason: str, request) -> None:
    UserLoginAttempt.objects.create(
        email=email.lower()[:255],
        ip=_client_ip(request),
        user_agent=(request.META.get("HTTP_USER_AGENT", "")[:400] if request else ""),
        success=success,
        reason=reason,
    )


def register_failed_login(user: User | None, email: str, request, reason: str = "bad_password") -> None:
    """Record a failed login and drive the failed-attempt lockout counters.

    Used for password failures AND 2FA challenge failures (reason
    "2fa_failed") so TOTP/recovery-code brute force hits the same lockout:
    after the configured threshold (default 5) the account locks for the
    configured window (default 15 minutes)."""
    from apps.platform.services.settings_service import get_setting

    threshold = int(get_setting("lockout_threshold", 5) or 5)
    window = int(get_setting("lockout_window_minutes", 15) or 15)
    record_login_attempt(email, False, reason, request)
    if user:
        user.failed_login_count = (user.failed_login_count or 0) + 1
        if user.failed_login_count >= threshold:
            user.locked_until = utcnow() + timedelta(minutes=window)
            user.failed_login_count = 0
            security_event("account_locked", actor_id=str(user.id), metadata={"window_minutes": window}, request=request, severity="warning")
        user.save(update_fields=["failed_login_count", "locked_until"])


def clear_lockout(user: User) -> None:
    user.failed_login_count = 0
    user.locked_until = None
    user.save(update_fields=["failed_login_count", "locked_until"])


def authenticate(email: str, password: str, request) -> tuple[User, bool]:
    """Returns (user, needs_2fa). Raises AuthError with generic messages to
    prevent enumeration. After the password check the caller's org security
    policies are enforced (require_2fa, IP allowlist) — a violation raises
    403 before any token is issued."""
    email = (email or "").strip().lower()
    user = User.objects.filter(email=email).first()
    generic = AuthError(401, "invalid_credentials", "Invalid email or password.")
    if user is None:
        record_login_attempt(email, False, "bad_password", request)
        raise generic
    if not user.is_active:
        record_login_attempt(email, False, "disabled", request)
        raise generic
    if user.is_suspended:
        record_login_attempt(email, False, "suspended", request)
        raise AuthError(403, "suspended", "This account is suspended.")
    if user.locked_until and user.locked_until > utcnow():
        record_login_attempt(email, False, "locked", request)
        raise AuthError(423, "locked", "Account temporarily locked after failed attempts. Try again later.")
    if not check_password(password, user.password):
        register_failed_login(user, email, request)
        raise generic
    enforce_org_login_policies(user, request)
    if user.is_2fa_enabled and user.twofa_confirmed_at:
        record_login_attempt(email, True, "ok", request)  # password stage OK
        return user, True
    clear_lockout(user)
    record_login_attempt(email, True, "ok", request)
    audit("auth.login", actor_id=str(user.id), request=request)
    return user, False


# --- org security policy gates ---------------------------------------------------

def _user_active_orgs(user: User):
    """Organizations the user belongs to through an active membership."""
    from apps.orgs.models import Organization

    return Organization.objects.filter(
        memberships__user=user, memberships__status="active"
    ).distinct()


def _org_session_cap_days(user: User) -> int | None:
    """Smallest session_max_days across the user's active orgs (None = uncapped)."""
    caps = [
        int(v) for v in
        _user_active_orgs(user).values_list("session_max_days", flat=True)
        if v
    ]
    return min(caps) if caps else None


def _ip_in_allowlist(ip: str | None, cidrs: list) -> bool:
    """True when ip falls inside at least one CIDR of the allowlist.
    Malformed entries never match (and are ignored, not fatal)."""
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for cidr in cidrs or []:
        try:
            if addr in ipaddress.ip_network(str(cidr).strip(), strict=False):
                return True
        except ValueError:
            continue
    return False


def enforce_org_login_policies(user: User, request=None) -> None:
    """Org security-policy gates applied right after password verification.

    Raises AuthError 403 "2fa_required" when any of the user's active orgs
    mandates two-factor authentication and the account has no confirmed
    enrollment, and 403 "ip_not_allowed" when a non-empty org IP allowlist
    does not cover the client IP (audited as a security event). Either way no
    token is issued."""
    orgs = list(_user_active_orgs(user))
    if not orgs:
        return
    if any(org.require_2fa for org in orgs) and not (user.is_2fa_enabled and user.twofa_confirmed_at):
        raise AuthError(
            403, "2fa_required",
            "Your organization requires two-factor authentication. Enroll it from Security settings, then sign in again.",
        )
    ip = _client_ip(request)
    for org in orgs:
        allowlist = org.ip_allowlist or []
        if allowlist and not _ip_in_allowlist(ip, allowlist):
            security_event(
                "ip_not_allowed", actor_id=str(user.id), org_id=str(org.id),
                metadata={"ip": ip or None}, request=request, severity="warning",
            )
            raise AuthError(
                403, "ip_not_allowed",
                "You are signing in from an IP address outside your organization's allowlist.",
            )


# --- challenge token (2FA) ------------------------------------------------------

def issue_challenge_token(user: User) -> str:
    """Short-lived 2FA challenge JWT (300s TTL), signed by the active rotated
    signing key so key rotation applies to the login flow too."""
    return issue_auth_token(typ="challenge", sub=str(user.id), ttl_seconds=300)


def verify_challenge(user: User, code: str | None, recovery_code: str | None, request=None) -> None:
    """Verify the 2FA challenge (TOTP or a single recovery code).

    Failures feed the SAME failed-login lockout counters as password login
    (UserLoginAttempt reason "2fa_failed" + failed_login_count → account
    locked after the configured threshold, default 5, for the configured
    window, default 15 minutes) and are audited as security events, so
    recovery-code brute force is bounded. Success clears the lockout and
    audits the login."""
    if user.locked_until and user.locked_until > utcnow():
        record_login_attempt(user.email, False, "locked", request)
        raise AuthError(423, "locked", "Account temporarily locked after failed attempts. Try again later.")
    ok = False
    if code:
        ok = verify_totp(user, code)
    elif recovery_code:
        ok = consume_recovery_code(user, recovery_code)
    if not ok:
        register_failed_login(user, user.email, request, reason="2fa_failed")
        security_event(
            "2fa_failed", actor_id=str(user.id),
            metadata={"method": "recovery_code" if recovery_code else "totp"},
            request=request, severity="warning",
        )
        raise AuthError(401, "invalid_2fa", "Invalid verification code.")
    clear_lockout(user)
    audit("auth.login", actor_id=str(user.id), request=request)


# --- password recovery -----------------------------------------------------------

def forgot_password(email: str, request) -> None:
    """Generic response regardless of existence (no enumeration)."""
    from core.ratelimit import rate_limit

    ip = _client_ip(request) or "unknown"
    ok, _, _ = rate_limit(f"forgot-password:{ip}", "10/3600")
    if not ok:
        return
    email = (email or "").strip().lower()
    user = User.objects.filter(email=email).first()
    if user:
        raw = _issue_email_token(user, "reset_password", ttl_hours=2)
        audit("auth.password_reset_requested", actor_id=str(user.id), request=request)
        return raw


def reset_password(raw_token: str, new_password: str, request) -> User:
    user = consume_email_token(raw_token, "reset_password")
    try:
        validate_password(new_password, email=user.email)
    except ValidationError as exc:
        raise AuthError(400, "weak_password", exc.message)
    user.password = make_password(new_password)
    user.save(update_fields=["password"])
    revoke_all_families(str(user.id))  # invalidate all sessions
    audit("auth.password_reset", actor_id=str(user.id), target_type="user", target_id=str(user.id), request=request)
    return user


@transaction.atomic
def change_password(user: User, current: str, new_password: str, request) -> None:
    if not check_password(current, user.password):
        raise AuthError(400, "wrong_password", "Current password is incorrect.")
    try:
        validate_password(new_password, email=user.email)
    except ValidationError as exc:
        raise AuthError(400, "weak_password", exc.message)
    user.password = make_password(new_password)
    user.save(update_fields=["password"])
    UserSession.objects.filter(user=user, revoked_at__isnull=True).exclude(
        family_id=None
    ).update(revoked_at=utcnow())  # invalidate all sessions incl. current
    audit("auth.password_changed", actor_id=str(user.id), target_type="user", target_id=str(user.id), request=request)


# --- 2FA ------------------------------------------------------------------------

def _encrypt_secret(secret: str) -> bytes:
    f = _fernet()
    if not f:
        return secret.encode()  # dev fallback — production requires FERNET_KEY
    return f.encrypt(secret.encode())


def _decrypt_secret(blob: bytes | None) -> str | None:
    if not blob:
        return None
    f = _fernet()
    if not f:
        return blob.decode()
    try:
        return f.decrypt(bytes(blob)).decode()
    except InvalidToken:
        return None


def enroll_2fa(user: User, password: str) -> dict:
    """(Re-)generate the TOTP enrollment secret after re-authentication.

    The account password is REQUIRED: a stolen session must not be able to
    re-bind 2FA. Mismatch raises 403 invalid_credentials (same code as the
    login flow so clients handle it identically)."""
    if not check_password(password, user.password):
        raise AuthError(403, "invalid_credentials", "Password confirmation failed.")
    secret = pyotp.random_base32()
    user.twofa_secret_enc = _encrypt_secret(secret)
    user.save(update_fields=["twofa_secret_enc"])
    totp = pyotp.TOTP(secret)
    uri = totp.provisioning_uri(name=user.email, issuer_name="AetherSchedule")
    qr_b64 = _qr_png_b64(uri)
    return {"secret": secret, "otpauth_uri": uri, "qr_png_base64": qr_b64}


def _qr_png_b64(content: str) -> str:
    img = qrcode.make(content)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def activate_2fa(user: User, code: str) -> list[str]:
    if not verify_totp(user, code):
        raise AuthError(400, "invalid_code", "Invalid verification code.")
    secret = _decrypt_secret(user.twofa_secret_enc)
    if not secret:
        raise AuthError(400, "not_enrolled", "Enroll 2FA first.")
    codes = [secrets.token_hex(5) for _ in range(10)]  # 10-char codes
    user.recovery_codes = [hash_token(c) for c in codes]
    user.is_2fa_enabled = True
    user.twofa_confirmed_at = utcnow()
    user.save(update_fields=["recovery_codes", "is_2fa_enabled", "twofa_confirmed_at"])
    audit("auth.2fa_enabled", actor_id=str(user.id), target_type="user", target_id=str(user.id))
    return codes


def verify_totp(user: User, code: str) -> bool:
    secret = _decrypt_secret(user.twofa_secret_enc)
    if not secret:
        return False
    totp = pyotp.TOTP(secret)
    return totp.verify(code.strip().replace(" ", ""), valid_window=1)


def consume_recovery_code(user: User, code: str) -> bool:
    h = hash_token(code.strip())
    if h in (user.recovery_codes or []):
        remaining = [c for c in user.recovery_codes if c != h]
        user.recovery_codes = remaining
        user.save(update_fields=["recovery_codes"])
        return True
    return False


def regenerate_recovery_codes(user: User, password: str) -> list[str]:
    if not check_password(password, user.password):
        raise AuthError(400, "wrong_password", "Password confirmation failed.")
    codes = [secrets.token_hex(5) for _ in range(10)]
    user.recovery_codes = [hash_token(c) for c in codes]
    user.save(update_fields=["recovery_codes"])
    audit("auth.recovery_codes_regenerated", actor_id=str(user.id))
    return codes


def disable_2fa(user: User, password: str) -> None:
    if not check_password(password, user.password):
        raise AuthError(400, "wrong_password", "Password confirmation failed.")
    user.is_2fa_enabled = False
    user.twofa_secret_enc = None
    user.recovery_codes = []
    user.twofa_confirmed_at = None
    user.save(update_fields=["is_2fa_enabled", "twofa_secret_enc", "recovery_codes", "twofa_confirmed_at"])
    audit("auth.2fa_disabled", actor_id=str(user.id), target_type="user", target_id=str(user.id))


# --- profile / account lifecycle -------------------------------------------------

@transaction.atomic
def update_profile(user: User, data: dict, request=None) -> User:
    allowed = {
        "full_name", "display_name", "bio", "contact_email", "phone", "job_title",
        "company", "timezone", "language", "date_format", "time_format",
        "week_start", "profile_visibility",
    }
    for key, value in (data or {}).items():
        if key in allowed:
            setattr(user, key, value)
    # v3.0 server-truth timezone: a profile-supplied zone is verified against
    # the IANA database and recorded as source "profile"; the value the client
    # sends is validated, never taken blindly.
    if "timezone" in (data or {}):
        from aether_shared.tz_truth import is_valid_zone

        if not is_valid_zone(user.timezone):
            from django.http import Http404  # noqa: F401
            from core.api import ApiError

            raise ApiError(400, "invalid_timezone", "Unknown IANA timezone.")
        user.tz_source = "profile"
    user.save()
    audit("user.updated", actor_id=str(user.id), target_type="user", target_id=str(user.id),
          metadata={"fields": list((data or {}).keys())}, request=request)
    return user


# --- avatar ----------------------------------------------------------------------

_AVATAR_EXTENSIONS = {"png": ".png", "jpeg": ".jpg", "webp": ".webp"}


def set_avatar(user: User, upload, request=None) -> dict:
    """Validate and store a profile avatar upload (multipart field 'file').

    The type is decided by magic bytes (PNG/JPEG/WebP via
    core.validators.detect_image_type), the size cap comes from
    aether_shared.constants.AVATAR_MAX_BYTES, and the file is written to
    UPLOADS_DIR/avatars/<user_id><ext> — served by the platform app's safe
    public route at /uploads/avatars/<file>. A previous avatar with a
    different extension is deleted so no orphans accumulate."""
    from aether_shared.constants import AVATAR_MAX_BYTES
    from core.validators import detect_image_type

    if upload is None:
        raise AuthError(400, "missing_file", "Field 'file' is required.")
    if upload.size and upload.size > AVATAR_MAX_BYTES:
        raise AuthError(
            400, "file_too_large",
            f"Avatar must be at most {AVATAR_MAX_BYTES // (1024 * 1024)} MB.",
        )
    ext = _AVATAR_EXTENSIONS.get(detect_image_type(upload.read(16)))
    if not ext:
        raise AuthError(400, "unsupported_image", "Avatar must be a PNG, JPEG or WebP image.")
    upload.seek(0)
    avatars_dir = Path(settings.UPLOADS_DIR) / "avatars"
    avatars_dir.mkdir(parents=True, exist_ok=True)
    old_path = avatars_dir / user.avatar if user.avatar else None
    target = avatars_dir / f"{user.id}{ext}"
    with open(target, "wb") as fh:
        for chunk in upload.chunks():
            fh.write(chunk)
    if old_path and old_path != target and old_path.is_file():
        try:
            old_path.unlink()
        except OSError:
            pass
    user.avatar = target.name
    user.save(update_fields=["avatar"])
    user_event(str(user.id), "user.avatar_updated", request=request)
    return {"avatar_url": f"/uploads/avatars/{target.name}"}


def clear_avatar(user: User, request=None) -> None:
    """Remove the profile avatar: deletes the stored file and clears the
    user.avatar field (the public profile then renders the initials fallback)."""
    if user.avatar:
        path = Path(settings.UPLOADS_DIR) / "avatars" / user.avatar
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
    user.avatar = ""
    user.save(update_fields=["avatar"])
    user_event(str(user.id), "user.avatar_removed", request=request)


def export_user_data(user: User) -> dict:
    from apps.orgs.models import Membership
    from apps.scheduling.models import Booking

    return {
        "user": {
            "email": user.email, "full_name": user.full_name, "display_name": user.display_name,
            "timezone": user.timezone, "language": user.language, "created_at": user.created_at.isoformat(),
            "email_verified": user.email_verified, "is_2fa_enabled": user.is_2fa_enabled,
        },
        "memberships": [
            {"org": str(m.org.name), "role": m.role, "joined_at": m.joined_at.isoformat()}
            for m in Membership.objects.filter(user=user).select_related("org")
        ],
        "bookings": [
            {
                "event": str(b.event_type.name), "starts_at": b.starts_at.isoformat(),
                "status": b.status, "attendee_name": b.attendee_name,
            }
            for b in Booking.objects.filter(host_user=user).select_related("event_type")[:1000]
        ],
        "sessions": [
            {"device": s.device, "ip": s.ip, "created_at": s.created_at.isoformat(), "revoked": s.revoked_at is not None}
            for s in user.sessions.all()[:200]
        ],
        "login_attempts": [
            {"ip": a.ip, "success": a.success, "reason": a.reason, "at": a.created_at.isoformat()}
            for a in UserLoginAttempt.objects.filter(email=user.email)[:200]
        ],
        "exported_at": utcnow().isoformat(),
    }


def delete_account(user: User, password: str) -> None:
    """Soft delete with grace period; purge job removes permanently."""
    if not check_password(password, user.password):
        raise AuthError(400, "wrong_password", "Password confirmation failed.")
    user.is_active = False
    user.is_suspended = True
    user.suspension_reason = "self_deletion"
    user.suspended_at = utcnow()
    user.email = f"deleted+{user.id}@{user.email.split('@')[-1]}" if "@" in user.email else f"deleted+{user.id}@invalid"
    user.save(update_fields=["is_active", "is_suspended", "suspension_reason", "suspended_at", "email"])
    revoke_all_families(str(user.id))
    audit("user.deleted", actor_id=str(user.id), target_type="user", target_id=str(user.id), metadata={"grace": True})
