"""envcontrol services — silent re-auth, UI state snapshots, timezone
verification, provider tests, bootstrap generation, audit helpers."""
from __future__ import annotations

import json
import logging

from django.conf import settings

import aether_shared.bootstrap_store as bs
import aether_shared.runtime_config as rc
import aether_shared.rotation as rot
import aether_shared.tz_truth as tzt
from aether_shared.utils import utcnow

log = logging.getLogger("aether.envcontrol")


def audit_config(action: str, *, key: str = "", old_masked: str = "",
                 new_masked: str = "", reason: str = "", ip: str | None = None,
                 metadata: dict | None = None, actor: str = "system") -> None:
    from apps.envcontrol.models import ConfigAuditLog

    ConfigAuditLog.objects.create(
        actor=actor, action_type=action, key=key, old_masked=old_masked,
        new_masked=new_masked, reason=reason, ip=ip, metadata=metadata or {},
    )


def require_runtime_encryption() -> None:
    """Guard for endpoints that encrypt/decrypt runtime config secrets.

    aether_shared.runtime_config raises a bare RuntimeError when FERNET_KEY
    is missing; endpoints call this first so the operator gets an explicit
    400 (message key: encryption_unavailable) instead of a 500."""
    from core.api import ApiError

    try:
        rc._fernet()
    except RuntimeError as exc:
        raise ApiError(
            400, "encryption_unavailable",
            "FERNET_KEY not configured — runtime secret encryption is unavailable.",
        ) from exc


# --------------------------------------------------------------------------------------
# timezone verification
# --------------------------------------------------------------------------------------

def update_verified_timezone(user, *, zone_hint: str | None = None,
                             ip: str | None = None, org_tz: str | None = None) -> dict:
    """Server-truth resolution + persistence. Client hint NEVER wins over the
    server sources; mismatches are logged to rotation telemetry."""
    zone, source = tzt.resolve_timezone(
        profile_tz=user.timezone if tzt.is_valid_zone(user.timezone) else None,
        ip_address=ip, org_tz=org_tz, client_hint=zone_hint,
    )
    changed = False
    if zone != user.timezone:
        user.timezone = zone
        changed = True
    if source != getattr(user, "tz_source", ""):
        user.tz_source = source
        changed = True
    if changed:
        user.save(update_fields=["timezone", "tz_source"])
    return {"zone": zone, "source": source, "changed": changed}


def user_rotation_status(user) -> dict:
    env = rot.get_envelope(str(user.id))
    zone = user.timezone or "UTC"
    from aether_shared.tz_truth import seconds_until_local_midnight

    return {
        "user_id": str(user.id),
        "email": user.email,
        "zone": zone,
        "tz_source": getattr(user, "tz_source", "utc"),
        "schedule_enabled": env["schedule_enabled"] if env else True,
        "silent_reauth": env["silent_reauth"] if env else True,
        "last_rotation": env["rotated_at"].isoformat() if env and env["rotated_at"] else None,
        "current_fingerprint": env["fingerprints"].get("current", "") if env else "",
        "next_midnight_seconds": seconds_until_local_midnight(zone),
    }


# --------------------------------------------------------------------------------------
# UI state snapshots (pre-rotation snapshot -> exact restore)
# --------------------------------------------------------------------------------------

SNAPSHOT_TTL = 900  # 15 minutes in Redis; durable copy in Postgres


def save_ui_snapshot(user, session_id: str, snapshot: dict) -> dict:
    from apps.envcontrol.models import UiStateSnapshot
    from core.ratelimit import redis_client

    snap = {
        "route": snapshot.get("route") or "/",
        "scroll": snapshot.get("scroll", 0),
        "modal": snapshot.get("modal") or None,
        "drawer": snapshot.get("drawer") or None,
        "form_drafts": snapshot.get("form_drafts") or {},
        "calendar_view": snapshot.get("calendar_view") or None,
        "date_range": snapshot.get("date_range") or None,
        "active_org": snapshot.get("active_org") or None,
        "filters": snapshot.get("filters") or {},
        "tabs": snapshot.get("tabs") or {},
        "in_progress": snapshot.get("in_progress") or {},
        "saved_at": utcnow().isoformat(),
    }
    row = UiStateSnapshot.objects.create(
        user_id=str(user.id), session_id=session_id or "", snapshot=snap,
    )
    try:
        redis_client().setex(
            f"ui:snapshot:{user.id}:{session_id}", SNAPSHOT_TTL, json.dumps({"id": str(row.id), **snap}),
        )
    except Exception:  # noqa: BLE001
        pass
    return snap


def load_ui_snapshot(user, session_id: str) -> dict | None:
    from apps.envcontrol.models import UiStateSnapshot
    from core.ratelimit import redis_client

    try:
        raw = redis_client().get(f"ui:snapshot:{user.id}:{session_id}")
        if raw:
            data = json.loads(raw)
            UiStateSnapshot.objects.filter(id=data.get("id")).update(restored_at=utcnow())
            return data
    except Exception:  # noqa: BLE001
        pass
    row = (UiStateSnapshot.objects.filter(user_id=str(user.id), session_id=session_id)
           .order_by("-created_at").first())
    if not row:
        row = UiStateSnapshot.objects.filter(user_id=str(user.id)).order_by("-created_at").first()
    if row:
        row.restored_at = utcnow()
        row.save(update_fields=["restored_at"])
        return row.snapshot
    return None


# --------------------------------------------------------------------------------------
# provider connection tests
# --------------------------------------------------------------------------------------

PROVIDERS = {
    "smtp": "EMAIL",
    "message_sender": "MESSAGING",
    "deepseek": "AI",
    "google_oauth": "OAUTH",
    "linkedin": "LINKEDIN",
}


def test_provider(provider: str) -> dict:
    """Lightweight connectivity/credential smoke test per provider using the
    runtime config service (never the bootstrap file)."""
    import socket

    if provider == "smtp":
        host = rc.get_secret("smtp.host")
        port = int(rc.get_config("smtp.port", 587))
        if not host:
            return {"ok": False, "error": "config_required", "detail": "smtp.host not set"}
        try:
            with socket.create_connection((host, port), timeout=5):
                return {"ok": True, "detail": f"connected to {host}:{port}"}
        except OSError as exc:
            return {"ok": False, "error": "connection_failed", "detail": str(exc)}
    if provider == "deepseek":
        # DeepSeek API — the platform's ONLY AI provider since the lean-stack
        # migration. The health test verifies the key is configured and the
        # account responds to a /models probe.
        from core.deepseek_client import ai_health

        health = ai_health()
        if health["online"]:
            return {"ok": True,
                    "detail": f"deepseek online: {health['model']} ({len(health['models_installed'])} models)"}
        if not health["api_key_configured"]:
            return {"ok": False, "error": "not_configured",
                    "detail": "DEEPSEEK_API_KEY is not set — add it in the administrator panel (Configuration → AI)."}
        return {"ok": False, "error": "connection_failed",
                "detail": f"DeepSeek API not responding at {health['base_url']} — verify the key and network egress."}
    if provider == "linkedin":
        # LinkedIn API — the fifth (operator-owned) external API: house
        # research, daily topics, profile audits. Connectivity = the OAuth
        # token resolves a member profile.
        from core.linkedin import health as linkedin_health

        h = linkedin_health()
        if h["connected"]:
            return {"ok": True,
                    "detail": f"linkedin connected as {h['profile'].get('name') or 'member'}"}
        if not h["token_present"]:
            return {"ok": False, "error": "not_configured",
                    "detail": "LINKEDIN_ACCESS_TOKEN is not set — complete the OAuth flow in "
                              "Configuration → LinkedIn (auth-url → paste ?code=)."}
        return {"ok": False, "error": "connection_failed",
                "detail": "LinkedIn token present but the /v2/userinfo probe failed — the token "
                          "may have expired; refresh it or redo the OAuth flow."}
    if provider == "redis":
        try:
            rc.cfg_redis().ping()
            return {"ok": True, "detail": "redis ping ok"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "connection_failed", "detail": str(exc)}
    if provider == "database":
        try:
            from sqlalchemy import text

            with rc._sqla_engine().connect() as conn:
                conn.execute(text("SELECT 1"))
            return {"ok": True, "detail": "select 1 ok"}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "connection_failed", "detail": str(exc)}
    # generic: presence check
    key = rc.get_secret(f"{provider}.secret") or rc.get_secret(f"{provider}.api_key")
    if key:
        return {"ok": True, "detail": "credential present (fingerprint only)"}
    return {"ok": False, "error": "config_required", "detail": f"{provider} credentials not set"}


# --------------------------------------------------------------------------------------
# bootstrap / setup wizard support
# --------------------------------------------------------------------------------------

def generate_bootstrap_secrets() -> dict:
    """Fresh bootstrap values (called from the dashboard 'Setup & Bootstrap'
    screen). Existing DATABASE_URL / REDIS_URL are preserved — only secrets
    rotate. Never returns raw secrets to the caller."""
    data = bs.load_bootstrap(apply_to_environ=False) or bs.generate_bootstrap_values(
        include_setup_token=False,
    )
    fresh = bs.generate_bootstrap_values(include_setup_token=False)
    data.update({k: fresh[k] for k in
                 ("BOOTSTRAP_SECRET_KEY", "BOOTSTRAP_JWT_SECRET", "BOOTSTRAP_FERNET_KEY")})
    path = bs.write_bootstrap(data)
    audit_config("bootstrap.generate", metadata={"path": str(path)})
    return {"written": True, "path": str(path), "secret_keys": list(fresh)}


def setup_status() -> dict:
    state = rc.get_system_state(force=True)
    has_bootstrap = bs.bootstrap_exists()
    return {
        "bootstrap_present": has_bootstrap,
        "setup_token_active": bs.setup_token_active() if has_bootstrap else False,
        "setup_mode": state.get("setup_mode", True),
        "master_kill": state.get("master_kill", True),
        "config_version": state.get("config_version", 1),
        "engine": "v3.0-zero-env",
    }
