"""accounts.api — auth, profile, sessions, 2FA, GDPR export, dashboard.

Implements the endpoint table in docs/CONTRACTS.md §"accounts.api". Views are
thin adapters: parse request.json, delegate to apps.accounts.services, shape
the JSON response. AuthError raised by services is mapped onto the standard
error envelope via ApiError with the same status/code. Emails are never sent
synchronously in the request — core.mail.queue_email persists an outbox row
delivered by the platform beat task.

Isolation rules: every user-scoped query filters by request.auth.user_id;
sensitive fields (password, twofa_secret_enc, raw recovery codes) never leave
the service layer.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from datetime import timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

import aether_shared.jwt as shared_jwt
from aether_shared import altcha as altcha_lib
from aether_shared.net import client_ip
from aether_shared.utils import utcnow

from core.api import ApiError, api_route, error_response, paginate
from core.audit import user_event
from core.mail import queue_email

from apps.accounts import services
from apps.accounts.models import User, UserLoginAttempt, UserSession
from apps.accounts.services import AuthError
from apps.orgs.models import Membership
from apps.platform.models import Notification
from apps.scheduling.models import AvailabilitySchedule, Booking, EventType

# Booking buckets for the dashboard overview
_TODAY_STATUSES = ("hold", "pending_approval", "confirmed", "completed")
_UPCOMING_STATUSES = ("confirmed", "pending_approval")


def _svc(fn, *args, **kwargs):
    """Call a services function, mapping AuthError onto the error envelope."""
    try:
        return fn(*args, **kwargs)
    except AuthError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


def _captcha(body: dict) -> None:
    """Enforce the ALTCHA human check on public write surfaces. Maps the
    shared module's errors onto the standard API error envelope."""
    try:
        altcha_lib.require_solved((body or {}).get("altcha"))
    except altcha_lib.AltchaError as exc:
        raise ApiError(exc.status, exc.code, exc.message) from None


@api_route(methods=("GET",), auth="public")
def auth_captcha_challenge(request):
    """Issue one ALTCHA proof-of-work challenge; no browser cookie is required."""
    return altcha_lib.issue_challenge()


def user_dict(u: User) -> dict:
    """Public-safe profile serializer (no secrets)."""
    return {
        "id": str(u.id),
        "email": u.email,
        "full_name": u.full_name,
        "display_name": u.display_name,
        "timezone": u.timezone,
        "language": u.language,
        "date_format": u.date_format,
        "time_format": u.time_format,
        "week_start": u.week_start,
        "email_verified": u.email_verified,
        "is_2fa_enabled": u.is_2fa_enabled,
        "is_platform_admin": u.is_platform_admin,
        "account_type": getattr(u, "account_type", "consumer"),
        "business_verified": getattr(u, "account_type", "consumer") == "business",
        "has_avatar": bool(u.avatar),
        "avatar_url": f"/uploads/avatars/{u.avatar}" if u.avatar else None,
        "public_slug": u.public_slug,
        "created_at": u.created_at.isoformat(),
    }


def _session_dict(s: UserSession) -> dict:
    return {
        "id": str(s.id),
        "device": s.device,
        "ip": s.ip,
        "created_at": s.created_at.isoformat(),
        "last_seen_at": s.last_seen_at.isoformat(),
        "revoked": s.revoked_at is not None,
    }


def _booking_dict(b) -> dict:
    return {
        "id": str(b.id),
        "event_type": b.event_type.name,
        "event_type_slug": b.event_type.slug,
        "starts_at": b.starts_at.isoformat(),
        "ends_at": b.ends_at.isoformat(),
        "status": b.status,
        "attendee_name": b.attendee_name,
        "attendee_email": b.attendee_email,
        "location_type": b.location_type,
    }


def _current_user(request) -> User:
    user = User.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not user:
        raise ApiError(401, "unauthorized", "Authentication required.")
    return user


# --- registration + email verification ------------------------------------------


@api_route(methods=("POST",), auth="public", rate=settings.RATE_LIMIT_REGISTER)
def auth_register(request):
    body = request.json
    _captcha(body)
    user, verify_token = _svc(
        services.register_user,
        email=body.get("email") or "",
        password=body.get("password") or "",
        full_name=body.get("full_name") or "",
        tos_accepted=bool(body.get("tos_accepted")),
        privacy_accepted=bool(body.get("privacy_accepted")),
        request=request,
    )
    queue_email(
        key="verify_email",
        to_email=user.email,
        context={"verify_url": f"{settings.SITE_URL}/verify-email?token={verify_token}"},
        locale=user.language,
        user_id=str(user.id),
    )
    return {"user": user_dict(user), "verification_sent": True}, 201


@api_route(methods=("POST",), auth="public", rate="30/3600")
def auth_verify_email(request):
    _svc(services.verify_email, request.json.get("token") or "", request)
    return {"verified": True}


@api_route(methods=("POST",), auth="user")
def auth_resend_verification(request):
    user = _current_user(request)
    raw = _svc(services.resend_verification, user, request)
    queue_email(
        key="verify_email",
        to_email=user.email,
        context={"verify_url": f"{settings.SITE_URL}/verify-email?token={raw}"},
        locale=user.language,
        user_id=str(user.id),
    )
    return {}, 204


# --- login / tokens ---------------------------------------------------------------


@api_route(methods=("POST",), auth="public", rate=settings.RATE_LIMIT_LOGIN)
def auth_login(request):
    body = request.json
    user, needs_2fa = _svc(
        services.authenticate,
        body.get("email") or "",
        body.get("password") or "",
        request,
    )
    if needs_2fa:
        return {"challenge_required": True, "challenge_token": services.issue_challenge_token(user)}
    access, refresh, _session = services.issue_session(
        user, remember=bool(body.get("remember")), request=request
    )
    payload = {"access": access, "refresh": refresh, "user": user_dict(user)}
    return _with_refresh_cookie(JsonResponse(payload), refresh, user, request)


@api_route(methods=("POST",), auth="public")
def auth_2fa_challenge(request):
    """Complete a 2FA login: verify TOTP or a recovery code, issue the pair.

    Hardened against code brute force: rate limited 5/300s per
    (path, client IP, username-hash) — the username comes from the challenge
    token's sub claim — and every failed verification feeds the shared
    failed-login lockout counters (see services.verify_challenge)."""
    import hashlib

    from core.ratelimit import rate_limit

    body = request.json
    try:
        claims = shared_jwt.decode_token(body.get("challenge_token") or "", expected_typ="challenge")
    except Exception:  # noqa: BLE001 — any JWT failure is an auth failure here
        raise ApiError(401, "invalid_challenge", "Challenge token is invalid or expired.") from None
    user = User.objects.filter(id=claims.get("sub"), is_active=True).first()
    if not user or not (user.is_2fa_enabled and user.twofa_confirmed_at):
        raise ApiError(401, "invalid_challenge", "Challenge token is invalid or expired.")
    email_hash = hashlib.sha256(user.email.encode()).hexdigest()[:32]
    allowed, _, retry = rate_limit(
        f"2fa-challenge:{request.path}:{client_ip(request)}:{email_hash}", "5/300"
    )
    if not allowed:
        resp = error_response(429, "rate_limited", "Too many verification attempts. Please retry later.")
        resp["Retry-After"] = str(retry)
        return resp
    _svc(services.verify_challenge, user, body.get("code"), body.get("recovery_code"), request)
    access, refresh, _session = services.issue_session(user, request=request)
    payload = {"access": access, "refresh": refresh, "user": user_dict(user)}
    return _with_refresh_cookie(JsonResponse(payload), refresh, user, request)


# --- refresh-token cookie transport ------------------------------------------------
# Browsers get the refresh token as an httpOnly SameSite=Lax cookie scoped to
# /api/v1/auth/ so XSS in the SPA cannot exfiltrate it from localStorage; the
# JSON body still carries the token for SDK/CLI/non-browser clients.

REFRESH_COOKIE = "aether_rt"


def _refresh_cookie_kwargs() -> dict:
    return {
        "key": REFRESH_COOKIE,
        "httponly": True,
        "samesite": "Lax",
        "secure": not settings.DEBUG,
        "path": "/api/v1/auth/",
    }


def _with_refresh_cookie(response: HttpResponse, refresh: str, user, request) -> HttpResponse:
    ttl_days = services.refresh_days_for_user(user)
    kwargs = _refresh_cookie_kwargs()
    kwargs["max_age"] = int(ttl_days * 86400)
    response.set_cookie(value=refresh, **kwargs)
    return response


@api_route(methods=("POST",), auth="public", rate="60/60")
def auth_token_refresh(request):
    raw = request.json.get("refresh") or request.COOKIES.get(REFRESH_COOKIE) or ""
    if not raw:
        raise ApiError(400, "invalid_request", "Field 'refresh' is required.")
    access, refresh, user = _svc(services.rotate_refresh, raw, request)
    resp = JsonResponse({"access": access, "refresh": refresh})
    if user is not None:
        resp = _with_refresh_cookie(resp, refresh, user, request)
    return resp


@api_route(methods=("POST",), auth="user")
def auth_logout(request):
    """Revoke the current session family (refresh rotation chain dies)."""
    family = request.auth.family_id
    if family:
        revoked = UserSession.objects.filter(family_id=family, revoked_at__isnull=True).update(
            revoked_at=utcnow()
        )
        user_event(
            request.auth.user_id,
            "auth.logout",
            metadata={"family_id": str(family), "sessions": revoked},
            request=request,
        )
    resp = JsonResponse({}, status=204)
    resp.delete_cookie(key=REFRESH_COOKIE, path="/api/v1/auth/")
    return resp


# --- password recovery -------------------------------------------------------------


@api_route(methods=("POST",), auth="public", rate="10/3600")
def auth_forgot_password(request):
    """Generic 200 regardless of account existence (no enumeration)."""
    _captcha(request.json)
    email = (request.json.get("email") or "").strip().lower()
    raw = services.forgot_password(email, request)
    if raw:
        queue_email(
            key="reset_password",
            to_email=email,
            context={
                "reset_url": f"{settings.SITE_URL}/reset-password?token={raw}",
                "email": email,
            },
        )
    return {"status": "ok"}


@api_route(methods=("POST",), auth="public", rate="10/3600")
def auth_reset_password(request):
    body = request.json
    _svc(services.reset_password, body.get("token") or "", body.get("new_password") or "", request)
    return {"status": "ok"}


# --- profile / account lifecycle -----------------------------------------------------


@api_route(methods=("GET", "PATCH"), auth="user")
def me_profile(request):
    if request.method == "PATCH":
        user = _svc(services.update_profile, _current_user(request), request.json, request)
        return user_dict(user)
    return user_dict(_current_user(request))


@api_route(methods=("GET",), auth="user")
def me_sessions(request):
    qs = UserSession.objects.filter(user_id=request.auth.user_id).order_by("-created_at")
    return paginate(request, qs, _session_dict)


@api_route(methods=("DELETE",), auth="user")
def me_session_revoke(request, session_id):
    _svc(services.revoke_session, str(session_id), _current_user(request), request)
    return {}, 204


@api_route(methods=("POST",), auth="user")
def me_sessions_revoke_others(request):
    n = _svc(
        services.revoke_other_sessions, _current_user(request), request.auth.family_id, request
    )
    return {"revoked": n}


@api_route(methods=("POST",), auth="user", rate="10/3600")
def me_calendar_feed_rotate(request):
    """POST /api/v1/me/calendar-feed/rotate

    The per-user ICS feed is addressed by an unguessable-but-static UUID
    token (`/feeds/<token>.ics`). A leaked subscription URL previously meant
    permanent exposure of the user's booking calendar; rotation issues a
    fresh token so stale links stop working immediately."""
    from aether_shared.utils import utcnow

    from core.audit import audit

    user = _current_user(request)
    user.calendar_feed_token = uuid.uuid4()
    user.save(update_fields=["calendar_feed_token"])
    audit("user.calendar_feed_rotated", actor_id=str(user.id), target_type="user",
          target_id=str(user.id), request=request)
    return {
        "rotated": True,
        "rotated_at": utcnow().isoformat(),
        "feed_path": f"/feeds/{user.calendar_feed_token}.ics",
    }


@api_route(methods=("GET",), auth="user")
def me_login_history(request):
    user = _current_user(request)
    rows = UserLoginAttempt.objects.filter(email=user.email).order_by("-created_at")[:50]
    return {
        "items": [
            {
                "id": r.id,
                "ip": r.ip,
                "success": r.success,
                "reason": r.reason,
                "user_agent": r.user_agent,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@api_route(methods=("POST",), auth="user")
def me_password(request):
    body = request.json
    _svc(
        services.change_password,
        _current_user(request),
        body.get("current_password") or "",
        body.get("new_password") or "",
        request,
    )
    return {"status": "ok"}


@api_route(methods=("POST",), auth="user")
def me_delete_account(request):
    _svc(services.delete_account, _current_user(request), request.json.get("password") or "")
    return {}, 204


@api_route(methods=("GET",), auth="user")
def me_export(request):
    return services.export_user_data(_current_user(request))


# --- avatar ------------------------------------------------------------------------


@csrf_exempt
def me_avatar(request):
    """POST /api/v1/me/avatar (multipart field 'file') and DELETE.

    This view deliberately does NOT go through api_route: its JSON body
    parser would reject a multipart body with 400. Auth and the error
    envelope mirror api_route exactly (Bearer JWT user session required,
    ApiError/AuthError mapped onto the standard error envelope) and uploads
    are rate limited per user. Serving happens through the platform app's
    safe public route (/uploads/avatars/<file>, traversal-proof)."""
    from core.auth import resolve_auth
    from core.ratelimit import rate_limit

    try:
        ctx = resolve_auth(request)
        if ctx is None or ctx.kind != "user":
            raise ApiError(401, "unauthorized", "Authentication required.")
        request.auth = ctx  # mirror api_route so _current_user() works
        if request.method == "DELETE":
            services.clear_avatar(_current_user(request), request)
            return HttpResponse(status=204)
        if request.method != "POST":
            raise ApiError(405, "method_not_allowed", f"{request.method} not allowed here")
        allowed, _, retry = rate_limit(f"avatar-upload:{ctx.user_id}", "10/3600")
        if not allowed:
            raise ApiError(429, "rate_limited", "Too many avatar uploads. Please retry later.")
        result = _svc(services.set_avatar, _current_user(request), request.FILES.get("file"), request)
        return JsonResponse(result)
    except ApiError as exc:
        return error_response(exc.status, exc.code, exc.message, exc.details)


# --- 2FA ------------------------------------------------------------------------


@api_route(methods=("POST",), auth="user")
def me_2fa_enroll(request):
    """Start 2FA enrollment. The account password is required — a stolen
    session must not be able to re-bind 2FA (403 invalid_credentials on
    mismatch)."""
    user = _current_user(request)
    return _svc(services.enroll_2fa, user, request.json.get("password") or "")


@api_route(methods=("POST",), auth="user")
def me_2fa_activate(request):
    codes = _svc(services.activate_2fa, _current_user(request), request.json.get("code") or "")
    return {"recovery_codes": codes}


@api_route(methods=("POST",), auth="user")
def me_2fa_disable(request):
    _svc(services.disable_2fa, _current_user(request), request.json.get("password") or "")
    return {}, 204


@api_route(methods=("POST",), auth="user")
def me_2fa_recovery_codes_regenerate(request):
    codes = _svc(
        services.regenerate_recovery_codes,
        _current_user(request),
        request.json.get("password") or "",
    )
    return {"recovery_codes": codes}


# --- dashboard ---------------------------------------------------------------------


@api_route(methods=("GET",), auth="user")
def me_overview(request):
    user = _current_user(request)
    now = utcnow()
    # "today" is the USER's own today: local midnight in their verified
    # timezone converted back to UTC — never a UTC-midnight window.
    try:
        tz = ZoneInfo(user.timezone) if user.timezone else None
    except Exception:  # noqa: BLE001 — unknown zone falls back to UTC
        tz = None
    tz = tz or dt_timezone.utc
    day_start = (
        now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(dt_timezone.utc)
    )

    today = Booking.objects.filter(
        host_user=user,
        starts_at__gte=day_start,
        starts_at__lt=day_start + timedelta(days=1),
        status__in=_TODAY_STATUSES,
    ).select_related("event_type").order_by("starts_at")
    upcoming = Booking.objects.filter(
        host_user=user, starts_at__gte=now, status__in=_UPCOMING_STATUSES
    ).select_related("event_type").order_by("starts_at")[:10]

    return {
        "today": [_booking_dict(b) for b in today],
        "upcoming": [_booking_dict(b) for b in upcoming],
        "pending_approvals": Booking.objects.filter(host_user=user, status="pending_approval").count(),
        "unread_notifications": Notification.objects.filter(user=user, read_at__isnull=True).count(),
        "checklist": {
            "org_exists": Membership.objects.filter(user=user, status="active").exists(),
            "event_type_created": EventType.objects.filter(
                owner_user=user, deleted_at__isnull=True
            ).exists(),
            "availability_set": AvailabilitySchedule.objects.filter(user=user).exists(),
            "first_booking": Booking.objects.filter(host_user=user).exists(),
        },
    }


# --------------------------------------------------------------------------------------
# social authentication (django-allauth)
# --------------------------------------------------------------------------------------


@api_route(methods=("GET",), auth="public")
def social_providers(request):
    """Which social login providers are enabled on this deployment.

    A provider appears with enabled=True only when its OAuth credentials are
    present in the environment — the UI must not render dead buttons. For an
    enabled provider the frontend links to /api/v1/auth/social/<id>/login.
    """
    from apps.accounts.social_registry import SOCIAL_PROVIDER_CATALOG, social_providers_enabled

    registry = social_providers_enabled()
    by_id = {c["id"]: c for c in registry["catalog"]}
    from django.urls import reverse

    items = []
    for pid, cfg in SOCIAL_PROVIDER_CATALOG.items():
        entry = by_id.get(pid, {})
        login_url = None
        if entry.get("enabled"):
            try:
                login_url = reverse(f"{pid}_login")
            except Exception:
                login_url = None  # provider app not installed — never render a dead link
        items.append({
            "id": pid,
            "label": cfg["label"],
            "enabled": bool(entry.get("enabled") and login_url),
            "login_url": login_url,
        })
    return {"providers": items, "any_enabled": any(p["enabled"] for p in items)}


@api_route(methods=("POST",), auth="public", rate="30/300")
def social_exchange(request):
    """Trade a single-use social auth exchange code for the JWT session pair.

    Codes are issued by the allauth adapter redirect
    ({FRONTEND_URL}/auth/social/callback?code=...) and are hashed, expiring
    (5 min) and single use — claimed atomically (guarded UPDATE) so two
    concurrent consumers can never both win, the same guarantee as the
    reset-password tokens."""
    import hashlib

    from apps.accounts.models import AuthToken

    code = request.json.get("code") or ""
    if not code:
        raise ApiError(400, "missing_code", "A social exchange code is required.")
    token = AuthToken.objects.filter(
        purpose="social_exchange", token_hash=hashlib.sha256(code.encode()).hexdigest()).first()
    if not token:
        raise ApiError(401, "invalid_code", "Social auth code is invalid or expired.")
    claimed = AuthToken.objects.filter(
        id=token.id, purpose="social_exchange", used_at__isnull=True,
        expires_at__gt=utcnow(),
    ).update(used_at=utcnow())
    if claimed != 1:
        raise ApiError(401, "invalid_code", "Social auth code is invalid or expired.")
    user = token.user
    if not user.is_active:
        raise ApiError(403, "inactive_user", "This account is no longer active.")
    user.email_verified = True  # provider-verified email counts as verified
    user.save(update_fields=["email_verified"])
    access, refresh, _session = services.issue_session(user, request=request)
    user_event(str(user.id), "auth.social_login", request=request)
    return {"access": access, "refresh": refresh, "user": user_dict(user)}


@api_route(methods=("GET",), auth="user")
def social_accounts(request):
    """List the social accounts linked to the authenticated user."""
    from allauth.socialaccount.models import SocialAccount

    rows = SocialAccount.objects.filter(user_id=request.auth.user_id)
    return {"accounts": [
        {"id": str(a.pk), "provider": a.provider, "provider_account_uid": a.uid}
        for a in rows
    ]}


@api_route(methods=("DELETE",), auth="user")
def social_account_disconnect(request, account_id):
    """Unlink a social account. The account always keeps its password login."""
    from allauth.socialaccount.models import SocialAccount

    account = SocialAccount.objects.filter(user_id=request.auth.user_id, pk=account_id).first()
    if not account:
        raise ApiError(404, "not_found", "No such social account on this user.")
    linked_count = SocialAccount.objects.filter(user_id=request.auth.user_id).count()
    if linked_count == 1 and not user_dict_has_usable_password(request.auth.user_id):
        raise ApiError(400, "last_auth_method", "Set a password before unlinking your only social account.")
    account.delete()
    user_event(str(request.auth.user_id), "auth.social_unlinked", request=request)
    return {"disconnected": True}


def user_dict_has_usable_password(user_id: str) -> bool:
    from apps.accounts.models import User

    user = User.objects.filter(id=user_id).first()
    return bool(user and user.has_usable_password())
