"""ALTCHA proof-of-work captcha (open source, GDPR-friendly — no third party,
no cookies, no tracking). https://altcha.org — MIT licensed protocol.

Used to protect public write surfaces (registration, password reset, public
booking creation, waitlist claims, the embeddable widget) from scripted abuse.

Zero-config: the HMAC secret is derived from the deployment's JWT secret
(Django and the engine share it via the bootstrap store), so both backends
verify challenges identically without extra settings.

Flow:
    1. GET /api/v1/captcha/challenge       -> {algorithm, challenge, salt,
                                              maxnumber, signature}
    2. browser widget brute-forces number  where sha256(salt + number) == challenge
    3. client submits base64(payload JSON) in the `altcha` field
    4. server verifies: hash matches, HMAC matches, number within range,
       salt fresh (TTL)
    5. for one-shot surfaces the server additionally calls consume_payload()
       which marks the challenge hash used in Redis (SETNX + remaining TTL) so
       a captured payload cannot be replayed.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

ALGORITHM = "SHA-256"
MAXNUMBER_DEFAULT = 250_000          # browser solves this in well under 2s
TTL_SECONDS = 20 * 60                # a challenge stays valid for 20 minutes


class AltchaError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


def secret() -> bytes:
    """HMAC key shared by Django + engine. Derived from the deployment's JWT
    secret so the bootstrap store does not require an additional configuration value.

    Resolution: JWT_SECRET → SECRET_KEY → BOOTSTRAP_SECRET_KEY →
    BOOTSTRAP_JWT_SECRET (bootstrap file applied to the environment on miss).
    When none is configured this RAISES RuntimeError — there is deliberately no
    silent default, a captcha signed with a known static key protects nothing.
    Dev escape hatch: AETHER_ALLOW_INSECURE_ALTCHA=1 keeps the historical
    "insecure-dev-key" derivation for local sandboxes only.
    """
    raw = ""
    for name in ("JWT_SECRET", "SECRET_KEY", "BOOTSTRAP_SECRET_KEY", "BOOTSTRAP_JWT_SECRET"):
        value = os.environ.get(name)
        if value:
            raw = value
            break
    if not raw:
        try:
            from aether_shared.bootstrap_store import load_bootstrap

            load_bootstrap(apply_to_environ=True)
        except Exception:  # noqa: BLE001
            pass
        for name in ("JWT_SECRET", "SECRET_KEY", "BOOTSTRAP_SECRET_KEY", "BOOTSTRAP_JWT_SECRET"):
            value = os.environ.get(name)
            if value:
                raw = value
                break
    if not raw:
        if os.environ.get("AETHER_ALLOW_INSECURE_ALTCHA", "").strip().lower() in ("1", "true", "yes", "on"):
            raw = "insecure-dev-key"
        else:
            raise RuntimeError(
                "No ALTCHA HMAC secret available: set JWT_SECRET (or SECRET_KEY / "
                "BOOTSTRAP_SECRET_KEY / BOOTSTRAP_JWT_SECRET via the bootstrap store). "
                "Local development only: set AETHER_ALLOW_INSECURE_ALTCHA=1 to bypass."
            )
    return hashlib.sha256(f"altcha:{raw}".encode()).digest()


def _hmac_hex(data: str) -> str:
    return hmac.new(secret(), data.encode(), hashlib.sha256).hexdigest()


def issue_challenge(maxnumber: int = MAXNUMBER_DEFAULT) -> dict:
    """Build one challenge per the ALTCHA spec: challenge = sha256(salt + number)
    for a secret random number ≤ maxnumber; the widget brute-forces it.
    Salt carries an issuing timestamp so verification can reject stale
    challenges without server-side state."""
    ts = int(time.time())
    salt = f"{secrets.token_hex(12)}?ts={ts}"
    number = secrets.randbelow(maxnumber + 1)
    challenge = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
    return {
        "algorithm": ALGORITHM,
        "challenge": challenge,
        "maxnumber": maxnumber,
        "salt": salt,
        "signature": _hmac_hex(challenge),
    }


def _verified_data(payload: str | None) -> dict:
    """Parse + verify a solved ALTCHA payload; returns the payload dict.

    Raises AltchaError with a safe, user-presentable code on any failure.
    """
    if not payload or not isinstance(payload, str) or len(payload) > 8_000:
        raise AltchaError("captcha_missing", "Please complete the human check.")
    raw = payload.strip()
    if raw.startswith('"') and raw.endswith('"'):
        try:
            raw = json.loads(raw)
        except Exception:  # noqa: BLE001
            pass
    try:
        decoded = base64.b64decode(raw, validate=False)
        data = json.loads(decoded.decode("utf-8", "strict"))
    except Exception:  # noqa: BLE001
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001
            raise AltchaError("captcha_invalid", "Human check failed — please try again.")
    if not isinstance(data, dict):
        raise AltchaError("captcha_invalid", "Human check failed — please try again.")

    if data.get("algorithm") != ALGORITHM:
        raise AltchaError("captcha_invalid", "Human check failed — please try again.")
    salt = str(data.get("salt") or "")
    number = data.get("number")
    challenge = str(data.get("challenge") or "")
    signature = str(data.get("signature") or "")
    if not salt or not isinstance(number, int) or number < 0 or not challenge:
        raise AltchaError("captcha_invalid", "Human check failed — please try again.")

    # freshness first (cheap), then cryptography
    try:
        ts = int(salt.split("?ts=")[-1])
    except ValueError:
        raise AltchaError("captcha_invalid", "Human check expired — please try again.")
    age = time.time() - ts
    if age > TTL_SECONDS:
        raise AltchaError("captcha_expired", "Human check expired — please try again.")

    computed = hashlib.sha256(f"{salt}{number}".encode()).hexdigest()
    if not hmac.compare_digest(computed.encode(), challenge.encode()):
        raise AltchaError("captcha_invalid", "Human check failed — please try again.")
    if not hmac.compare_digest(_hmac_hex(challenge).encode(), signature.encode()):
        raise AltchaError("captcha_invalid", "Human check failed — please try again.")
    maxnumber = data.get("maxnumber")
    if isinstance(maxnumber, int) and number > maxnumber:
        raise AltchaError("captcha_invalid", "Human check failed — please try again.")
    return data


def verify_payload(payload: str | None) -> bool:
    """Verify a solved ALTCHA payload (base64 JSON or raw JSON string).

    Pure check — no server-side state. Raises AltchaError on any failure.
    Callers protecting one-shot surfaces must additionally call
    consume_payload() with a Redis client to prevent replay.
    """
    _verified_data(payload)
    return True


def consume_payload(payload: str | None, redis_client, ttl: int = TTL_SECONDS) -> bool:
    """Verify AND mark the challenge as used (single-shot consumption).

    Stores sha256(challenge) in Redis via SETNX with a TTL covering the
    challenge's remaining validity; a second submission of the same payload
    raises AltchaError("captcha_used").

    redis_client — a redis.Redis (sync) client; when None consumption is
    skipped (pure verification only). Redis outages fail OPEN here (logged):
    a captcha is abuse friction, never an availability gate.
    """
    data = _verified_data(payload)
    if redis_client is None:
        return True
    challenge = str(data.get("challenge") or "")
    salt = str(data.get("salt") or "")
    try:
        ts = int(salt.split("?ts=")[-1])
    except ValueError:
        ts = int(time.time())
    remaining = max(60, ttl - int(time.time() - ts))
    key = f"altcha:used:{hashlib.sha256(challenge.encode()).hexdigest()}"
    try:
        if not redis_client.set(key, b"1", nx=True, ex=remaining):
            raise AltchaError("captcha_used", "This human check was already used — please solve a new one.")
    except AltchaError:
        raise
    except Exception as exc:  # noqa: BLE001
        # best-effort: verification already succeeded; do not brick bookings on Redis blips
        import logging

        logging.getLogger("aether.altcha").warning(
            "altcha consume skipped (redis unavailable): %s", type(exc).__name__
        )
    return True


def require_solved(payload: str | None, redis_client=None) -> None:
    """Verify a payload and, when a Redis client is given, consume it."""
    if redis_client is None:
        verify_payload(payload)
    else:
        consume_payload(payload, redis_client)
