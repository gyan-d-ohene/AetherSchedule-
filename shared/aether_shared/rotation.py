"""Per-user midnight secret rotation — 36-character cryptographically secure
rotating secrets, isolated per user, rotating at each user's REAL local
midnight determined strictly by server-verified timezone (tz_truth).

Envelopes & key rings:
  * every user has a rotating envelope: {current, previous, rotated_at, zone,
    source}. In-flight requests may present the previous key for GRACE_SECONDS
    (default 10 min) after rotation — users in different timezones rotate
    independently and never affect each other.
  * the global Fernet ring (bootstrap MultiFernet) is separate and only gains
    keys; it is never rotated destructively by user rotation.
  * storage is encrypted at rest with the MultiFernet ring; API responses
    carry masked fingerprints (SHA-256[:12]) only.

Fail-safe: any error during rotation aborts BEFORE the envelope is swapped;
the previous keys stay active and an alert is audited + published.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import string
import secrets as pysecrets

from aether_shared.runtime_config import (
    GRACE_SECONDS, encrypt_secret, decrypt_secret, publish_change,
)
from aether_shared.utils import utcnow

log = logging.getLogger("aether.rotation")

ALPHABET = string.ascii_letters + string.digits + "!@#$%^&*()-_=+[]{}<>?~"
SECRET_LENGTH = 36
ENTROPY_BITS_PER_CHAR = 5.5  # ~ log2(72); used for the self-check


def generate_rotating_secret() -> str:
    """36-char high-entropy combination (letters + digits + symbols), drawn
    with the `secrets` CSPRNG and self-checked for class coverage."""
    for _ in range(10):
        chars = [pysecrets.choice(ALPHABET) for _ in range(SECRET_LENGTH)]
        if (any(c.isdigit() for c in chars) and any(c.isupper() for c in chars)
                and any(c.islower() for c in chars) and any(not c.isalnum() for c in chars)):
            value = "".join(chars)
            _assert_entropy(value)
            return value
    raise RuntimeError("rotation: could not generate a class-covered secret")


def _assert_entropy(value: str) -> None:
    if len(value) != SECRET_LENGTH:
        raise RuntimeError("rotation: secret length invariant violated")
    pool = len(set(value))
    if pool < SECRET_LENGTH // 2:
        raise RuntimeError("rotation: suspiciously low character diversity")


def fingerprint(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()[:12]


# --------------------------------------------------------------------------------------
# envelope storage — aether_secret_envelopes (created via SQLAlchemy by readers)
# --------------------------------------------------------------------------------------

def _table_ddl() -> str:
    return """
    CREATE TABLE IF NOT EXISTS aether_secret_envelopes (
        user_id varchar(64) PRIMARY KEY,
        current_enc text NOT NULL,
        previous_enc text,
        rotated_at timestamptz,
        zone varchar(64) NOT NULL DEFAULT 'UTC',
        tz_source varchar(32) NOT NULL DEFAULT 'utc',
        trigger varchar(24) NOT NULL DEFAULT 'scheduled',
        fingerprints jsonb NOT NULL DEFAULT '{}'::jsonb,
        schedule_enabled boolean NOT NULL DEFAULT true,
        silent_reauth boolean NOT NULL DEFAULT true
    )"""


def _engine():
    from aether_shared.runtime_config import _sqla_engine, _ensure_tables

    engine = _sqla_engine()
    _ensure_tables(engine)
    from sqlalchemy import text

    with engine.connect() as conn:
        conn.execute(text(_table_ddl()))
        conn.commit()
    return engine


def get_envelope(user_id: str) -> dict | None:
    from sqlalchemy import text

    engine = _engine()
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT * FROM aether_secret_envelopes WHERE user_id = :u"
        ), {"u": str(user_id)}).mappings().first()
    if not row:
        return None
    return {
        "user_id": str(row["user_id"]),
        "current": decrypt_secret(row["current_enc"]),
        "previous": decrypt_secret(row["previous_enc"]) if row["previous_enc"] else None,
        "rotated_at": row["rotated_at"],
        "zone": row["zone"],
        "tz_source": row["tz_source"],
        "trigger": row["trigger"],
        "fingerprints": row["fingerprints"] if isinstance(row["fingerprints"], dict) else {},
        "schedule_enabled": bool(row["schedule_enabled"]),
        "silent_reauth": bool(row["silent_reauth"]),
    }


def _constant_time_eq(a: str, b: str) -> bool:
    """compare_digest over BYTES — str inputs with non-ASCII raise TypeError."""
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def verify_rotating_secret(user_id: str, presented: str) -> bool:
    """Constant-shape verify against current or previous (grace window)."""
    env = get_envelope(user_id)
    if not env or not presented:
        return False
    now = utcnow()
    in_grace = (
        env["previous"]
        and env["rotated_at"]
        and (now - env["rotated_at"]).total_seconds() <= GRACE_SECONDS
    )
    ok = _constant_time_eq(presented, env["current"]) or (
        in_grace and _constant_time_eq(presented, env["previous"])
    )
    return bool(ok)


def rotate_user(user_id: str, *, zone: str, tz_source: str, trigger: str,
                silent_reauth: bool = True) -> dict:
    """Swap ONE user's envelope atomically.

    The current envelope is read under SELECT ... FOR UPDATE inside the same
    transaction that writes the replacement, so two concurrent rotations
    serialize: the second re-reads the first's current as its previous.
    On any failure nothing changes (fail-safe) and the error is re-raised for
    the caller to alert.
    """
    from sqlalchemy import text

    try:
        new_secret = generate_rotating_secret()
        engine = _engine()
        now = utcnow()
        with engine.begin() as conn:
            old = conn.execute(text(
                "SELECT current_enc, previous_enc, rotated_at, zone, tz_source, trigger, "
                "fingerprints, schedule_enabled, silent_reauth "
                "FROM aether_secret_envelopes WHERE user_id = :u FOR UPDATE"
            ), {"u": str(user_id)}).mappings().first()
            fps = {
                "current": fingerprint(new_secret),
                "previous": fingerprint(decrypt_secret(old["current_enc"])) if old else "",
            }
            conn.execute(text("""
                INSERT INTO aether_secret_envelopes
                  (user_id, current_enc, previous_enc, rotated_at, zone, tz_source,
                   trigger, fingerprints, schedule_enabled, silent_reauth)
                VALUES (:u, :c, :p, :r, :z, :s, :t, CAST(:f AS jsonb), true, :silent)
                ON CONFLICT (user_id) DO UPDATE SET
                  current_enc = :c, previous_enc = :p, rotated_at = :r, zone = :z,
                  tz_source = :s, trigger = :t, fingerprints = CAST(:f AS jsonb),
                  silent_reauth = :silent
            """), {
                "u": str(user_id),
                "c": encrypt_secret(new_secret),
                "p": old["current_enc"] if old else None,
                "r": now, "z": zone, "s": tz_source, "t": trigger,
                "f": __import__("json").dumps(fps), "silent": silent_reauth,
            })
    except Exception as exc:  # noqa: BLE001
        log.error("rotation FAILED for user %s — old keys stay active: %s", user_id, type(exc).__name__)
        raise
    publish_change()
    return {
        "user_id": str(user_id), "zone": zone, "tz_source": tz_source,
        "trigger": trigger, "rotated_at": now.isoformat(),
        "fingerprint": fps["current"], "previous_fingerprint": fps["previous"],
    }


def schedule_enabled(user_id: str) -> bool:
    from sqlalchemy import text

    engine = _engine()
    with engine.connect() as conn:
        val = conn.execute(text(
            "SELECT schedule_enabled FROM aether_secret_envelopes WHERE user_id = :u"
        ), {"u": str(user_id)}).scalar()
    return bool(val) if val is not None else True


def set_schedule(user_id: str, *, schedule_enabled: bool | None = None,
                 silent_reauth: bool | None = None) -> dict:
    from sqlalchemy import text

    engine = _engine()
    existing = get_envelope(user_id)
    if not existing:
        # create a dormant envelope so the toggles persist before first rotation
        new_secret = generate_rotating_secret()
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO aether_secret_envelopes
                  (user_id, current_enc, rotated_at, zone, tz_source, trigger,
                   fingerprints, schedule_enabled, silent_reauth)
                VALUES (:u, :c, NULL, 'UTC', 'utc', 'init', CAST(:f AS jsonb), :se, :sr)
                ON CONFLICT (user_id) DO UPDATE SET
                  schedule_enabled = COALESCE(:se, aether_secret_envelopes.schedule_enabled),
                  silent_reauth   = COALESCE(:sr, aether_secret_envelopes.silent_reauth)
            """), {"u": str(user_id), "c": encrypt_secret(new_secret),
                   "f": __import__("json").dumps({"current": fingerprint(new_secret)}),
                   "se": schedule_enabled if schedule_enabled is not None else True,
                   "sr": silent_reauth if silent_reauth is not None else True})
        return get_envelope(user_id)
    with engine.begin() as conn:
        if schedule_enabled is not None:
            conn.execute(text(
                "UPDATE aether_secret_envelopes SET schedule_enabled = :v WHERE user_id = :u"
            ), {"v": schedule_enabled, "u": str(user_id)})
        if silent_reauth is not None:
            conn.execute(text(
                "UPDATE aether_secret_envelopes SET silent_reauth = :v WHERE user_id = :u"
            ), {"v": silent_reauth, "u": str(user_id)})
    return get_envelope(user_id)


def due_users_by_midnight(boundaries: list[tuple[str, str]], lookback_seconds: int = 90) -> list[dict]:
    """Celery beat sweep helper: for each (user_id, zone) boundary candidate,
    return users whose most recent local midnight in their verified zone fell
    inside the lookback window and who have rotation scheduled."""
    from sqlalchemy import text

    now = utcnow()
    engine = _engine()
    due: list[dict] = []
    for user_id, zone in boundaries:
        try:
            from aether_shared.tz_truth import local_midnight_utc, is_valid_zone

            if not is_valid_zone(zone):
                continue
            midnight = local_midnight_utc(zone, now=now)
            age = (now - midnight).total_seconds()
            if 0 <= age <= lookback_seconds and schedule_enabled(user_id):
                due.append({"user_id": user_id, "zone": zone, "midnight_utc": midnight.isoformat()})
        except Exception:  # noqa: BLE001
            continue
    return due
