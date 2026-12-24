"""Signed opaque tokens (guest booking management links, invitation proofs).

Payloads are base64url JSON + HMAC-SHA256 over Django's SECRET_KEY.
Tokens are single-scope: a booking management token can only touch that booking.
"""
from __future__ import annotations

import time
from typing import Any

from django.conf import settings

from aether_shared.utils import sign_payload, verify_payload

DEFAULT_MAX_AGE = 60 * 60 * 24 * 30  # 30 days


def issue_management_token(booking_id: str, *, ttl_seconds: int = DEFAULT_MAX_AGE) -> str:
    return sign_payload(
        {"b": booking_id, "iat": int(time.time()), "exp": int(time.time()) + ttl_seconds},
        settings.SECRET_KEY,
    )


def verify_management_token(token: str) -> str | None:
    """Verify a signed opaque token and return the booking id.

    Expiry is STRICT: the ``exp`` claim is required — a payload without it is
    rejected. (Every issuer of these tokens sets exp; accepting an exp-less
    payload would make an unexpiring link possible.)"""
    payload: dict[str, Any] | None = verify_payload(token, settings.SECRET_KEY)
    if not payload:
        return None
    exp = payload.get("exp")
    if not exp or int(exp) < int(time.time()):
        return None
    return payload.get("b")
