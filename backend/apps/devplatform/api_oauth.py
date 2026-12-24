"""OAuth 2.0 for AetherSchedule (features 16-19, 83).

Flows
  * authorization_code + PKCE (S256, RFC 7636) — "Sign in with Aether" / app
    installs: the challenge is bound into the grant at consent time and verified
    at the token endpoint for every authorization_code grant that carries one;
  * client_credentials         — server-to-server apps (org-scoped, live/test
    mode taken from the token request);
  * refresh_token              — rotation on every use with RFC 6819 §5.2.2.2
    reuse detection: replaying a rotated refresh token revokes all of the
    client's active tokens.
Endpoints
  GET  /api/v1/dev/oauth/authorize   — consent page (HTML) + JSON probe
  POST /api/v1/dev/oauth/consent     — approve/deny (session or JWT); the
                                       redirect_uri is validated against the
                                       client's registered URIs before any
                                       redirect is issued
  POST /api/v1/dev/oauth/token       — all grants, application/json or form
  POST /api/v1/dev/oauth/introspect  — RFC 7662 token introspection (own client
                                       or own org only; "active": false otherwise)
  POST /api/v1/dev/oauth/revoke      — RFC 7009 revocation
Access tokens are opaque bearer credentials (aoat_<prefix>.<secret>), hashed at
rest, scope-bounded, instantly revocable. The consent ledger records grants.
Consent-page interpolation is HTML-escaped; redirects are built only from the
validated redirect_uri with urlencode()-appended parameters.
"""
from __future__ import annotations

import base64
import hashlib
import secrets

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import constant_time_eq, hash_token, utcnow

from apps.devplatform.auth import DevAuthError, resolve_dev_context
from apps.devplatform.models import ConsentRecord, OAuthAccessToken, OAuthApplication, OAuthGrant
from apps.devplatform.scopes import scope_allows, validate_scopes
from apps.devplatform.v1 import DevApiError

OAUTH_ALLOWED_SCOPES = (
    "read:event_types", "read:availability", "read:bookings", "write:bookings",
    "read:waitlist", "write:waitlist", "read:holds", "write:holds",
    "read:scheduling_links", "write:scheduling_links", "read:calendars",
    "read:usage", "read:analytics", "read:webhooks", "write:webhooks",
    "read:customers", "write:customers", "agent:notify", "read:audit",
)
ACCESS_TTL_SECONDS = 3600
REFRESH_TTL_SECONDS = 30 * 86400
CODE_TTL_SECONDS = 600


def _client_from_request(request) -> OAuthApplication | None:
    """Extract client_id + secret from Basic auth or JSON/form body."""
    client_id = request.headers.get("X-Aether-Client-Id", "")
    client_secret = request.headers.get("X-Aether-Client-Secret", "")
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth[6:]).decode()
            client_id, _, client_secret = decoded.partition(":")
        except Exception:  # noqa: BLE001
            pass
    body = getattr(request, "json", None) or {}
    client_id = client_id or request.POST.get("client_id") or body.get("client_id") or ""
    client_secret = client_secret or request.POST.get("client_secret") or body.get("client_secret") or ""
    if not client_id:
        return None
    app = OAuthApplication.objects.filter(client_id=client_id).first()
    if not app or app.status != "approved":
        return None
    if app.is_confidential:
        if not client_secret or not constant_time_eq(app.client_secret_hash, hash_token(client_secret)):
            return None
    return app


def _issue_token(app: OAuthApplication, org, user, scopes: list[str], token_type: str,
                 mode: str = "live", previous_refresh_hash: str = "") -> dict:
    prefix = f"aoat_{secrets.token_hex(4)}"
    secret = secrets.token_urlsafe(24)
    refresh_raw = f"aort_{secrets.token_hex(4)}.{secrets.token_urlsafe(24)}"
    row = OAuthAccessToken.objects.create(
        application=app, org=org, user=user, token_prefix=prefix,
        token_hash=hash_token(f"{prefix}.{secret}"), refresh_hash=hash_token(refresh_raw),
        previous_token_hash=previous_refresh_hash,
        token_type=token_type, scopes=list(scopes), mode=mode,
        expires_at=utcnow() + _ttl(ACCESS_TTL_SECONDS),
    )
    return {
        "access_token": f"{prefix}.{secret}",
        "refresh_token": refresh_raw,
        "token_type": "Bearer",
        "expires_in": ACCESS_TTL_SECONDS,
        "scope": " ".join(scopes),
        "token_id": str(row.id),
    }


def _ttl(seconds: int):
    from datetime import timedelta

    return timedelta(seconds=seconds)


def _record_consent(org, actor_type: str, actor_id: str, subject: str, subject_id: str,
                    subject_name: str, scopes: list, action: str, request=None) -> None:
    try:
        ip = None
        if request is not None:
            fwd = request.META.get("HTTP_X_FORWARDED_FOR")
            ip = (fwd.split(",")[0].strip() if fwd else request.META.get("REMOTE_ADDR")) or None
        ConsentRecord.objects.create(
            org=org, actor_type=actor_type, actor_id=actor_id[:64], subject=subject,
            subject_id=subject_id[:64], subject_name=subject_name[:160],
            scopes=list(scopes), action=action, ip=ip,
        )
    except Exception:  # noqa: BLE001
        pass


@csrf_exempt
def oauth_token(request):
    """POST /api/v1/dev/oauth/token — grant dispatch."""
    from django.views.decorators.http import require_POST

    try:
        if request.method != "POST":
            raise DevApiError(405, "method_not_allowed")
        ctype = (request.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype:
            import json as _json

            try:
                request.json = _json.loads(request.body.decode() or "{}")
            except Exception:
                request.json = {}
        else:
            request.json = {k: v for k, v in request.POST.items()}
        body = request.json
        grant = (body.get("grant_type") or "").strip()

        if grant == "client_credentials":
            app = _client_from_request(request)
            if not app:
                return _oauth_error("invalid_client")
            mode = (str(body.get("mode") or "live")).strip().lower()
            if mode not in ("live", "test"):
                return _oauth_error("invalid_request", "mode must be 'live' or 'test'.")
            scopes = [s for s in (body.get("scope") or "").replace("+", " ").split() if s] or list(app.scopes or [])
            requested, rejected = validate_scopes(scopes, "extended")
            if rejected or any(not scope_allows(app.scopes or [], s) for s in requested):
                return _oauth_error("invalid_scope", "Requested scope exceeds the app's registered scopes.")
            tok = _issue_token(app, app.org, None, requested or list(app.scopes or []), "client_credentials", mode=mode)
            _record_consent(app.org, "agent", app.client_id, "oauth_app", str(app.id), app.name,
                            requested, "granted", request)
            return JsonResponse(tok)

        if grant == "authorization_code":
            app = _client_from_request(request)
            if not app:
                return _oauth_error("invalid_client")
            code = body.get("code") or ""
            redirect_uri = body.get("redirect_uri") or ""
            grant_row = OAuthGrant.objects.filter(code_hash=hash_token(str(code))).select_related("org", "user").first()
            if not grant_row or grant_row.application_id != app.id:
                return _oauth_error("invalid_grant", "Unknown authorization code.")
            if grant_row.consumed_at or grant_row.expires_at.timestamp() < utcnow().timestamp():
                return _oauth_error("invalid_grant", "Authorization code expired or already used.")
            if grant_row.redirect_uri != redirect_uri:
                return _oauth_error("invalid_grant", "redirect_uri mismatch.")
            if grant_row.code_challenge:
                verifier = body.get("code_verifier") or ""
                if not _pkce_ok(grant_row.code_challenge, grant_row.code_challenge_method, verifier):
                    return _oauth_error("invalid_grant", "PKCE verification failed.")
            grant_row.consumed_at = utcnow()
            grant_row.save(update_fields=["consumed_at"])
            tok = _issue_token(app, grant_row.org, grant_row.user, list(grant_row.scopes or []), "authorization_code")
            return JsonResponse(tok)

        if grant == "refresh_token":
            app = _client_from_request(request)
            if not app:
                return _oauth_error("invalid_client")
            refresh = body.get("refresh_token") or ""
            ref_hash = hash_token(str(refresh))
            row = OAuthAccessToken.objects.filter(refresh_hash=ref_hash, application=app).first()
            if not row:
                return _oauth_error("invalid_grant", "Unknown refresh token.")
            if row.rotated:
                # RFC 6819 reuse detection: an already-rotated refresh token is
                # being replayed — treat the family as compromised and revoke
                # every active token issued to this client.
                OAuthAccessToken.objects.filter(application=app, revoked_at__isnull=True).update(revoked_at=utcnow())
                _record_consent(row.org, "agent", app.client_id, "oauth_app", str(app.id), app.name,
                                list(row.scopes or []), "revoked", request)
                return _oauth_error("invalid_grant", "Refresh token reuse detected; all client tokens revoked.")
            if row.revoked_at:
                return _oauth_error("invalid_grant", "Refresh token revoked.")
            # rotation: single-use refresh token, successor links to this row
            row.rotated = True
            row.revoked_at = utcnow()
            row.save(update_fields=["rotated", "revoked_at"])
            tok = _issue_token(app, row.org, row.user, list(row.scopes or []), "refresh", row.mode,
                               previous_refresh_hash=ref_hash)
            return JsonResponse(tok)

        return _oauth_error("unsupported_grant_type")
    except DevApiError as exc:
        return JsonResponse(exc.payload, status=exc.status)


def _oauth_error(code: str, description: str | None = None) -> JsonResponse:
    desc = {"invalid_client": "Client authentication failed.",
            "invalid_grant": "Grant is invalid, expired, or already used.",
            "invalid_scope": "Scope exceeds the application's registration.",
            "invalid_request": "The request is missing a required parameter or has an invalid value.",
            "unsupported_grant_type": "grant_type must be client_credentials, authorization_code or refresh_token.",
            }.get(code, "OAuth error.")
    return JsonResponse({"error": code, "error_description": description or desc}, status=400)


def _pkce_ok(challenge: str, method: str, verifier: str) -> bool:
    """RFC 7636 S256 verification: BASE64URL-ENCODE(SHA256(ASCII(verifier))).
    Only S256 challenges are issued ("plain" is not supported)."""
    if not verifier or not challenge:
        return False
    if (method or "S256") != "S256":
        return False
    digest = hashlib.sha256(verifier.encode()).digest()
    computed = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return constant_time_eq(challenge, computed)


@csrf_exempt
def oauth_introspect(request):
    """RFC 7662 — POST /api/v1/dev/oauth/introspect (feature 19)."""
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    import json as _json

    try:
        body = _json.loads(request.body.decode() or "{}")
    except Exception:
        body = {k: v for k, v in request.POST.items()}
    token = body.get("token") or ""
    # the caller must authenticate with an app credential or any valid token
    try:
        caller = resolve_dev_context(request)
    except DevAuthError:
        caller = None
    if caller is None:
        return JsonResponse({"active": False}, status=401)
    prefix, _, _secret = token.partition(".")
    row = OAuthAccessToken.objects.filter(token_prefix=prefix).first()
    if not row or not constant_time_eq(row.token_hash, hash_token(token)):
        return JsonResponse({"active": False})
    if row.revoked_at or (row.expires_at and row.expires_at.timestamp() < utcnow().timestamp()):
        return JsonResponse({"active": False})
    # RFC 7662 authorization policy: the caller may only introspect tokens of
    # its own client (same client_id) or its own org — anything else is
    # reported as inactive instead of leaking metadata.
    caller_is_same_client = (
        caller.actor == "oauth" and caller.oauth_app_id
        and str(row.application_id or "") == str(caller.oauth_app_id))
    caller_is_same_org = caller.org is not None and str(row.org_id) == str(caller.org.id)
    if not (caller_is_same_client or caller_is_same_org):
        return JsonResponse({"active": False})
    return JsonResponse({
        "active": True,
        "scope": " ".join(row.scopes or []),
        "client_id": row.application.client_id if row.application else None,
        "org_id": str(row.org_id),
        "token_type": "Bearer",
        "exp": int(row.expires_at.timestamp()) if row.expires_at else None,
        "sub": str(row.user_id) if row.user_id else None,
    })


@csrf_exempt
def oauth_revoke(request):
    """RFC 7009 — POST /api/v1/dev/oauth/revoke."""
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    import json as _json

    try:
        body = _json.loads(request.body.decode() or "{}")
    except Exception:
        body = {k: v for k, v in request.POST.items()}
    token = body.get("token") or ""
    prefix, _, _secret = token.partition(".")
    row = OAuthAccessToken.objects.filter(token_prefix=prefix).first()
    if row and constant_time_eq(row.token_hash, hash_token(token)) and not row.revoked_at:
        row.revoked_at = utcnow()
        row.save(update_fields=["revoked_at"])
        _record_consent(row.org, "user", "self", "oauth_app", str(row.application_id) if row.application_id else "",
                        "", list(row.scopes or []), "revoked", request)
    return JsonResponse({"revoked": True})  # RFC: 200 regardless


# ----------------------------------------------------------------------------------
# authorization + consent (feature 17/83)
# ----------------------------------------------------------------------------------

CONSENT_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Authorize {app_name} — AetherSchedule</title>
<style>
 body{{font-family:ui-sans-serif,system-ui;margin:0;background:#f6f7fb;color:#0f172a;display:grid;place-items:center;min-height:100vh}}
 .card{{background:#fff;border-radius:16px;box-shadow:0 10px 40px rgba(15,23,42,.08);padding:32px;max-width:440px;width:92%}}
 h1{{font-size:20px;margin:0 0 4px}} .app{{color:#4f46e5;font-weight:700}}
 .org{{font-size:14px;color:#475569;margin-bottom:18px}}
 ul{{margin:0 0 20px;padding-left:18px;font-size:14px;line-height:1.7}}
 li{{font-family:ui-monospace,monospace;font-size:12.5px}}
 .row{{display:flex;gap:10px;justify-content:flex-end}}
 button{{border-radius:8px;padding:10px 18px;font-weight:600;border:0;cursor:pointer;font-size:14px}}
 .allow{{background:#4f46e5;color:#fff}} .deny{{background:#e2e8f0;color:#0f172a}}
 .note{{font-size:12px;color:#64748b;margin-top:16px}}
</style></head>
<body><div class="card">
 <h1>Connect <span class="app">{app_name}</span></h1>
 <p class="org">{app_name} wants to access <b>{org_name}</b> on AetherSchedule.</p>
 <ul>{scope_items}</ul>
 <div class="row">
  <form method="post" action="../consent" style="display:inline"><input type="hidden" name="client_id" value="{client_id}">
   <input type="hidden" name="decision" value="deny"><input type="hidden" name="state" value="{state}">
   <input type="hidden" name="code_challenge" value="{code_challenge}"><input type="hidden" name="code_challenge_method" value="{code_challenge_method}">
   <input type="hidden" name="redirect_uri" value="{redirect_uri}"><button class="deny">Deny</button></form>
  <form method="post" action="../consent" style="display:inline"><input type="hidden" name="client_id" value="{client_id}">
   <input type="hidden" name="decision" value="allow"><input type="hidden" name="state" value="{state}">
   <input type="hidden" name="code_challenge" value="{code_challenge}"><input type="hidden" name="code_challenge_method" value="{code_challenge_method}">
   <input type="hidden" name="redirect_uri" value="{redirect_uri}"><button class="allow">Allow access</button></form>
 </div>
 <p class="note">You can revoke access anytime in Dashboard → Developer → Connected apps. This choice is recorded in the consent ledger.</p>
</div></body></html>"""


def _scope_list_html(scopes) -> str:
    import html as _html

    labels = {
        "read:event_types": "Read your event types", "write:event_types": "Create and edit event types",
        "read:availability": "Read availability", "write:availability": "Edit availability",
        "read:bookings": "Read bookings", "write:bookings": "Create, reschedule and cancel bookings",
        "read:waitlist": "Read waitlists", "write:waitlist": "Manage waitlists",
        "read:holds": "Create slot holds", "write:holds": "Release slot holds",
        "read:calendars": "See calendar connection status", "read:usage": "See API usage",
        "read:customers": "Read customer directory", "write:customers": "Update customer records",
        "agent:notify": "Send agent notifications", "read:audit": "Read audit history",
    }
    return "".join(f"<li>{_html.escape(labels.get(s, s), quote=True)}</li>" for s in scopes)


def _redirect_with_params(uri: str, params: dict) -> str:
    """Append query parameters to an already-validated redirect URI with
    urlencode (never string-interpolated, so state/code stay URL-safe)."""
    from urllib.parse import urlencode

    clean = {k: v for k, v in params.items() if v is not None}
    if not clean:
        return uri
    sep = "&" if "?" in uri else "?"
    return f"{uri}{sep}{urlencode(clean)}"


def oauth_authorize(request):
    """GET /api/v1/dev/oauth/authorize — renders the consent page (feature 83).

    redirect_uri must be registered on the client; only S256 PKCE challenges
    are accepted (RFC 7636). The challenge travels through the consent form as
    hidden fields and is bound into the OAuthGrant at approval time. All
    interpolated values are HTML-escaped."""
    import html as _html

    from apps.accounts.models import User
    from apps.orgs.models import Membership

    params = request.GET
    client_id = params.get("client_id") or ""
    response_type = params.get("response_type") or ""
    redirect_uri = params.get("redirect_uri") or ""
    state = params.get("state") or ""
    scopes_raw = (params.get("scope") or "").replace("+", " ").split()
    code_challenge = params.get("code_challenge") or ""
    code_challenge_method = params.get("code_challenge_method") or "S256"

    app = OAuthApplication.objects.filter(client_id=client_id, status="approved").first()
    if not app:
        return JsonResponse({"error": "invalid_client", "error_description": "Unknown or unapproved client_id."}, status=400)
    if response_type != "code":
        return JsonResponse({"error": "unsupported_response_type"}, status=400)
    uris = app.redirect_uris or []
    if redirect_uri not in uris:
        return JsonResponse({"error": "invalid_request", "error_description": "redirect_uri is not registered for this app."}, status=400)
    if code_challenge and code_challenge_method != "S256":
        return JsonResponse({"error": "invalid_request",
                             "error_description": "code_challenge_method must be S256."}, status=400)
    if not code_challenge:
        code_challenge_method = ""
    requested_scopes = [s for s in scopes_raw if scope_allows(app.scopes or [], s)] or list(app.scopes or [])

    # consent requires an authenticated org session — resolve JWT from cookie or query
    from core.auth import resolve_auth

    ctx = resolve_auth(request)
    user = None
    org = None
    if ctx and ctx.kind == "user":
        user = User.objects.filter(id=ctx.user_id, is_active=True).first()
        org_slug = params.get("org")
        from apps.orgs.models import Organization

        if org_slug:
            org = Organization.objects.filter(slug=org_slug).first()
            if org and not Membership.objects.filter(org=org, user=user, status="active").exists():
                org = None
        if org is None and user:
            org = Organization.objects.filter(owner=user, status="active").first() or \
                Organization.objects.filter(memberships__user=user, memberships__status="active", status="active").first()
    if user is None or org is None:
        login_next = request.get_full_path()
        return JsonResponse({
            "error": "login_required",
            "error_description": "Open this URL in a logged-in AetherSchedule session.",
            "login_url": f"/login?next={login_next}",
        }, status=401)

    safe = {
        "app_name": _html.escape(app.name, quote=True),
        "org_name": _html.escape(org.name, quote=True),
        "scope_items": _scope_list_html(requested_scopes),
        "client_id": _html.escape(client_id, quote=True),
        "state": _html.escape(state, quote=True),
        "redirect_uri": _html.escape(redirect_uri, quote=True),
        "code_challenge": _html.escape(code_challenge, quote=True),
        "code_challenge_method": _html.escape(code_challenge_method, quote=True),
    }
    html = CONSENT_PAGE.format(**safe)
    return HttpResponse(html, content_type="text/html")


def oauth_consent(request):
    """POST /api/v1/dev/oauth/consent — approve/deny; issues the auth code.

    The redirect_uri is validated against the client's registered URIs before
    any redirect is built (same check as authorize), the PKCE challenge from
    authorize is persisted on the grant, and both allow/deny redirects target
    only the validated redirect_uri with urlencode()-appended parameters."""
    from apps.accounts.models import User
    from apps.orgs.models import Membership, Organization

    from core.auth import resolve_auth

    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    decision = request.POST.get("decision") or ""
    client_id = request.POST.get("client_id") or ""
    redirect_uri = request.POST.get("redirect_uri") or ""
    state = request.POST.get("state") or ""
    code_challenge = request.POST.get("code_challenge") or ""
    code_challenge_method = request.POST.get("code_challenge_method") or ""
    app = OAuthApplication.objects.filter(client_id=client_id, status="approved").first()
    if not app:
        return JsonResponse({"error": "invalid_client"}, status=400)
    if redirect_uri not in (app.redirect_uris or []):
        # fail closed: never redirect to a URI the client did not register
        return JsonResponse({"error": "invalid_request",
                             "error_description": "redirect_uri is not registered for this app."}, status=400)
    ctx = resolve_auth(request)
    user = User.objects.filter(id=ctx.user_id).first() if (ctx and ctx.kind == "user") else None
    org = Organization.objects.filter(owner=user, status="active").first() if user else None
    if org is None and user:
        m = Membership.objects.filter(user=user, status="active").select_related("org").first()
        org = m.org if m else None
    if user is None or org is None:
        return JsonResponse({"error": "login_required"}, status=401)

    if decision != "allow":
        _record_consent(org, "user", str(user.id), "oauth_app", str(app.id), app.name, [], "denied", request)
        return HttpResponse(_redirect_with_params(redirect_uri, {"error": "access_denied", "state": state}), status=302)

    if code_challenge and code_challenge_method != "S256":
        return JsonResponse({"error": "invalid_request",
                             "error_description": "code_challenge_method must be S256."}, status=400)
    scopes = [s for s in (app.scopes or []) if scope_allows(app.scopes, s)]
    code = f"ac_{secrets.token_urlsafe(32)}"
    OAuthGrant.objects.create(
        application=app, org=org, user=user, code_hash=hash_token(code),
        scopes=scopes, redirect_uri=redirect_uri,
        code_challenge=code_challenge, code_challenge_method="S256" if code_challenge else "",
        expires_at=utcnow() + _ttl(CODE_TTL_SECONDS),
    )
    _record_consent(org, "user", str(user.id), "oauth_app", str(app.id), app.name, scopes, "granted", request)
    return HttpResponse(_redirect_with_params(redirect_uri, {"code": code, "state": state}), status=302)
