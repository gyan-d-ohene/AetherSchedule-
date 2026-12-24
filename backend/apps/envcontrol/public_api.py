"""Public-facing envcontrol endpoints — mounted on the PUBLIC server.

  GET  /api/v1/config/bootstrap-status   (public: surfaces the public frontend
        needs to hide disabled features; SSE stream for instant propagation)
  POST /api/v1/auth/silent-refresh       (auth'd: silent re-auth after the
        per-user midnight rotation — fresh session pair, no login screen)
  GET  /api/v1/auth/rotation-notice      (auth'd: silent migration pending?)
  POST /api/v1/ui/snapshot               (auth'd: pre-rotation UI state)
  GET  /api/v1/ui/snapshot               (auth'd: exact restore after rotation)

Config VALUES and secrets are never exposed here — only open/closed booleans.
"""
from __future__ import annotations

from django.http import JsonResponse, StreamingHttpResponse

import aether_shared.runtime_config as rc

from apps.envcontrol import services as ecs
from core.api import api_route


@api_route(methods=("GET",), auth="public")
def config_bootstrap_status(request):
    state = rc.get_system_state()
    surfaces = state.get("surfaces", {})
    return {
        "config_version": state.get("config_version", 1),
        "system_active": not state.get("master_kill", True),
        "maintenance_message": state.get("maintenance_message", ""),
        "surfaces": {k: bool(v) for k, v in surfaces.items()
                     if k in ("public_site", "host_app", "api",
                              "notifications", "registration", "webhooks")},
    }


@api_route(methods=("GET",), auth="public", rate="30/60")
def config_stream(request):
    """SSE: pushes config_version + surface state so the public frontend
    hides/enables features instantly (no restart, no broken buttons).

    PUBLIC on purpose: the browser consumes it with EventSource, which cannot
    send Authorization headers. The payload is strictly non-sensitive surface
    state — master_kill / kill_all booleans, per-surface open/closed
    booleans, the maintenance banner text and the config version. No config
    values, no secrets, ever."""
    import time

    def event_stream():
        yield "retry: 3000\n\n"
        last_version = None
        for _ in range(600):  # ~30 min max connection
            version = rc.get_config_version()
            if version != last_version:
                state = rc.get_system_state()
                payload = _json({
                    "config_version": version,
                    "master_kill": bool(state["master_kill"]),
                    "kill_all": bool(state["kill_all"]),
                    "maintenance_message": str(state.get("maintenance_message", "")),
                    "surfaces": {k: bool(v) for k, v in state["surfaces"].items()},
                })
                yield f"event: config\ndata: {payload}\n\n"
                last_version = version
            time.sleep(3)
        yield "event: bye\ndata: {}\n\n"

    resp = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-store"
    resp["X-Accel-Buffering"] = "no"
    return resp


def _json(obj) -> str:
    import json

    return json.dumps(obj)


def _access_sid(access_jwt: str) -> str:
    """sid claim of a freshly issued access token (our own issuer output) —
    used to report the session id when a caller rotates via a refresh token
    instead of presenting an access token with a sid."""
    import aether_shared.jwt as shared_jwt

    try:
        return str(shared_jwt.decode_token(access_jwt).get("sid") or "")
    except Exception:  # noqa: BLE001
        return ""


@api_route(methods=("POST",), auth="user", rate="30/60")
def auth_silent_refresh(request):
    """POST /api/v1/auth/silent-refresh

    Called by the frontend the moment SSE/rotation notice says the user's
    rotating key changed. Does NOT mint a new session family per call: when
    the presented access token carries a sid, the SAME UserSession is kept
    and only its token pair rotates (fresh refresh hash stored — the previous
    refresh no longer verifies, reuse detection unchanged). A standard
    refresh token in the body rotates through the normal reuse-detecting
    path instead. Since 4.1 only session-bound access tokens may use this
    endpoint at all (impersonate/legacy sid-less tokens are rejected —
    silent refresh must never mint a session family).
    Response shape unchanged: token, refresh, session_id, restore, notice.
    """
    from apps.accounts.models import User, UserSession
    from apps.accounts.services import rotate_refresh, rotate_session_tokens
    from core.audit import audit
    from core.api import ApiError

    user = User.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not user:
        raise ApiError(401, "unauthorized", "Authentication required.")

    body = request.json or {}
    raw_refresh = body.get("refresh") or ""
    sid = request.auth.session_id
    # 4.1 hardening: only a session-bound ACCESS token may rotate silently.
    # The old "legacy sid-less token mints a fresh family" branch let any
    # sid-less bearer (e.g. an impersonation token) convert itself into a
    # days-long refresh chain for the target account — that escalation is
    # closed; those callers must present a refresh token or re-authenticate.
    if request.auth.typ != "access" or not sid:
        raise ApiError(401, "reauth_required", "This token cannot be silently refreshed — please sign in again.")
    session = UserSession.objects.filter(
        id=sid, user_id=user.id, revoked_at__isnull=True
    ).first()
    if session is not None:
        # same-family rotation: keep the session, rotate only its token pair
        access, refresh = rotate_session_tokens(session, request)
        session_id = str(session.id)
    elif raw_refresh:
        # standard rotating-refresh path (reuse detection included)
        access, refresh, _user = rotate_refresh(raw_refresh, request)
        session_id = _access_sid(access)
    else:
        raise ApiError(401, "reauth_required", "Session no longer active — please sign in again.")
    snapshot = ecs.load_ui_snapshot(user, session_id)
    audit("envcontrol.silent_refresh", actor_id=str(user.id),
          target_type="session", target_id=session_id, request=request)
    return {
        "token": access,
        "refresh": refresh,
        "session_id": session_id,
        "restore": snapshot or None,
        "notice": "Midnight maintenance completed — you're back where you left off.",
    }


@api_route(methods=("GET",), auth="user")
def auth_rotation_notice(request):
    """GET /api/v1/auth/rotation-notice — silent migration pending?"""
    from apps.accounts.models import User

    from core.ratelimit import redis_client

    user = User.objects.filter(id=request.auth.user_id).first()
    if not user:
        return {"rotation_pending": False, "zone": "UTC", "tz_source": "utc"}
    try:
        pending = redis_client().get(f"rotation:pending:{user.id}")
    except Exception:  # noqa: BLE001
        pending = None
    try:
        import aether_shared.rotation as rot

        env = rot.get_envelope(str(user.id))
    except Exception:  # noqa: BLE001
        env = None
    return {
        "rotation_pending": bool(pending),
        "silent_reauth": env["silent_reauth"] if env else True,
        "zone": user.timezone,
        "tz_source": getattr(user, "tz_source", "utc"),
        "last_rotation": env["rotated_at"].isoformat() if env and env["rotated_at"] else None,
    }


@api_route(methods=("POST",), auth="user", rate="60/60")
def ui_snapshot_save(request):
    sid = request.auth.session_id or ""
    snap = ecs.save_ui_snapshot(_user(request), sid, request.json or {})
    return {"saved": True, "snapshot": snap}


@api_route(methods=("GET",), auth="user")
def ui_snapshot_restore(request):
    sid = request.auth.session_id or ""
    snap = ecs.load_ui_snapshot(_user(request), sid)
    return {"snapshot": snap or None}


def _user(request):
    from apps.accounts.models import User

    return User.objects.filter(id=request.auth.user_id).first()
