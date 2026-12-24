"""Fernet field encryption — the single helper used for every ``*_enc`` column.

Key ring: ``FERNET_KEY`` is the primary key; ``FERNET_PREVIOUS_KEYS`` (comma
separated, oldest last) are decryption-only fallbacks, so rotating the primary
key never orphans data encrypted under a previous one (MultiFernet tries the
primary first, then the rest). The bootstrap store seeds both names, matching
``aether_shared.runtime_config._fernet``.

Behaviour when no key is configured:
  * encrypt_secret returns None (NULL column) so environments without a key
    still boot — and every *_enc write then logs one warning per process, so
    silently dropped secrets are visible in logs instead of invisible.
  * decrypt_secret returns None for unreadable blobs (wrong/rotated-away key)
    and callers treat it as "not configured".
Production guard: settings.py refuses to boot with DEBUG=0 and no FERNET_KEY,
so the None paths below are dev-only by construction.
"""
from __future__ import annotations

import logging

from django.conf import settings

logger = logging.getLogger("aether.crypto")

_warned_no_key = False


def _keys() -> list[str]:
    keys: list[str] = []
    primary = getattr(settings, "FERNET_KEY", None)
    if primary:
        keys.append(str(primary))
    for extra in (getattr(settings, "FERNET_PREVIOUS_KEYS", "") or "").split(","):
        extra = extra.strip()
        if extra:
            keys.append(extra)
    return keys


def fernet():
    keys = _keys()
    if not keys:
        return None
    from cryptography.fernet import Fernet, MultiFernet

    return MultiFernet([Fernet(k.encode()) for k in keys])


def encrypt_secret(value: str | None) -> bytes | None:
    """Encrypt a secret for storage in a *_enc BinaryField."""
    global _warned_no_key
    if value is None or value == "":
        return None
    f = fernet()
    if f is None:
        if not _warned_no_key:
            logger.warning(
                "encrypt_secret called without FERNET_KEY configured — "
                "secret is NOT encrypted at rest (and stored as None)."
            )
            _warned_no_key = True
        return None
    return f.encrypt(value.encode())


def decrypt_secret(value: bytes | None) -> str | None:
    """Decrypt a *_enc BinaryField back to plaintext (never logged/returned)."""
    if value is None:
        return None
    f = fernet()
    if f is None:
        return None
    try:
        return f.decrypt(bytes(value)).decode()
    except Exception:
        return None
