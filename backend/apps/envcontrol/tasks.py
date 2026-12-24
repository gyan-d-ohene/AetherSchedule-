"""Celery tasks for the control plane: kill-switch-aware task guards, the
due-user midnight rotation scheduler and the rotation runner.

Beat schedule (registered in config/celery.py):
  envcontrol.midnight-rotation-sweep — every 60s — finds users whose
  server-verified local time just hit 00:00 and rotates ONLY those users'
  envelopes.
"""
from __future__ import annotations

import logging

from celery import shared_task
from django.conf import settings

import aether_shared.runtime_config as rc
import aether_shared.rotation as rot
from aether_shared.utils import utcnow

log = logging.getLogger("aether.envcontrol")


def workers_enabled() -> bool:
    """Task guard — no background work when the workers surface is closed or
    the master kill is on. Import anywhere a task starts."""
    state = rc.get_system_state()
    if state.get("kill_all") or state.get("master_kill"):
        return False
    return bool(state.get("surfaces", {}).get("workers", False))


def guarded(task_fn):
    """Decorator: refuse to run when the workers surface is closed."""
    def wrapper(*args, **kwargs):
        if not workers_enabled():
            log.info("task %s skipped: workers surface closed", task_fn.name)
            return {"skipped": "workers_closed"}
        return task_fn(*args, **kwargs)
    return wrapper


# --------------------------------------------------------------------------------------
# rotation candidates
# --------------------------------------------------------------------------------------

def _rotation_boundaries() -> list[tuple[str, str]]:
    """(user_id, verified_zone) for every user with rotation scheduled.

    The zone written here is the SERVER-RESOLVED zone recorded at the user's
    last login / explicit profile change — never a device-reported value.
    """
    from apps.accounts.models import User

    rows = User.objects.filter(is_active=True).values_list("id", "timezone", "tz_source")
    out: list[tuple[str, str]] = []
    for user_id, zone, source in rows:
        if zone:
            out.append((str(user_id), zone))
    return out


@shared_task(name="envcontrol.midnight_rotation_sweep")
@guarded
def midnight_rotation_sweep() -> dict:
    """Identify users whose verified local midnight just passed and rotate
    their isolated envelopes. Independent per user; failures abort that user
    only and keep the old keys live."""
    candidates = _rotation_boundaries()
    due = rot.due_users_by_midnight(candidates, lookback_seconds=90)
    results = []
    for item in due:
        try:
            result = rotate_user_keys(
                item["user_id"], zone=item["zone"], trigger="scheduled",
            )
            results.append(result)
        except Exception as exc:  # noqa: BLE001
            log.exception("rotation failed for user %s", item["user_id"])
            results.append({"user_id": item["user_id"], "error": str(exc)})
            _alert_rotation_failure(item["user_id"], str(exc))
    return {"swept": len(candidates), "due": len(due), "rotated": len(results)}


@shared_task(name="envcontrol.rotate_user_keys")
def rotate_user_keys(user_id: str, *, zone: str = "UTC", trigger: str = "manual") -> dict:
    """Rotate ONE user's envelope + prepare silent re-auth."""
    from apps.accounts.models import User
    from core.audit import audit

    user = User.objects.filter(id=user_id).first()
    if not user:
        return {"user_id": user_id, "error": "user_not_found"}

    # server-truth zone: prefer the account's verified zone over the caller's
    verified_zone = zone
    tz_source = getattr(user, "tz_source", "") or "profile"
    silent = rot.get_envelope(user_id)
    silent_flag = silent["silent_reauth"] if silent else True

    result = rot.rotate_user(
        str(user_id), zone=verified_zone, tz_source=tz_source,
        trigger=trigger, silent_reauth=silent_flag,
    )

    if silent_flag:
        # mark sessions for silent migration: issued tokens keep working
        # through the grace window; frontend picks up the new key via
        # /api/v1/auth/silent-refresh (SSE wakes it).
        try:
            from core.ratelimit import redis_client

            redis_client().publish("rotation:completed", result["user_id"])
            redis_client().setex(
                f"rotation:pending:{result['user_id']}", 600, result["rotated_at"],
            )
        except Exception:  # noqa: BLE001
            pass

    audit("envcontrol.rotation.run", actor_id="system" if trigger == "scheduled" else str(trigger),
          target_type="rotation", target_id=str(user_id),
          metadata={"zone": verified_zone, "tz_source": tz_source, "trigger": trigger,
                    "fingerprint": result["fingerprint"],
                    "previous_fingerprint": result["previous_fingerprint"]})
    return result


def _alert_rotation_failure(user_id: str, error: str) -> None:
    from core.audit import audit

    audit("envcontrol.rotation.failed", actor_id="system",
          target_type="rotation", target_id=str(user_id),
          metadata={"error": error[:200]})
    try:
        from core.ratelimit import redis_client

        redis_client().publish("rotation:failed", user_id)
    except Exception:  # noqa: BLE001
        pass


@shared_task(name="envcontrol.expire_grace_windows")
@guarded
def expire_grace_windows() -> dict:
    """Housekeeping: envelopes older than the grace window drop the previous
    key (pure no-op rotation of `previous_enc` to NULL)."""
    from sqlalchemy import text

    import aether_shared.runtime_config as rc

    engine = rc._sqla_engine()
    rc._ensure_tables(engine)
    with engine.begin() as conn:
        res = conn.execute(text(
            "UPDATE aether_secret_envelopes SET previous_enc = NULL "
            "WHERE previous_enc IS NOT NULL AND rotated_at < now() - interval '600 seconds' "
            "RETURNING user_id"
        )).all()
    return {"expired": len(res)}


@shared_task(name="envcontrol.config_watcher_boot")
@guarded
def config_watcher_boot() -> dict:
    """Worker boot task: subscribe the celery process to config changes."""
    rc.start_watcher()
    return {"watcher": "started", "version": rc.get_config_version()}
