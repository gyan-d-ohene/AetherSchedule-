"""Small shared utilities used by both backends."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
import unicodedata
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime, timedelta, timezone
from typing import Any

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str, *, allow_unicode: bool = False) -> str:
    value = str(value).strip().lower()
    if not allow_unicode:
        value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return _SLUG_RE.sub("-", value).strip("-")[:80] or "item"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def sha256_hex(value: str | bytes) -> str:
    if isinstance(value, str):
        value = value.encode()
    return hashlib.sha256(value).hexdigest()


def hash_token(token: str) -> str:
    """Tokens stored at rest are SHA-256 hashes — the raw token is never persisted."""
    return sha256_hex(token)


def new_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def sign_payload(payload: dict[str, Any], secret: str) -> str:
    """Compact signed token: base64url(json).base64url(hmac-sha256)."""
    body = urlsafe_b64encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()).decode().rstrip("=")
    sig = urlsafe_b64encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return f"{body}.{sig}"


def verify_payload(token: str, secret: str, *, max_age_seconds: int | None = None) -> dict[str, Any] | None:
    try:
        body, sig = token.rsplit(".", 1)
        expected = urlsafe_b64encode(hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        if not constant_time_eq(sig, expected):
            return None
        padded = body + "=" * (-len(body) % 4)
        payload = json.loads(urlsafe_b64decode(padded))
        if max_age_seconds is not None:
            issued = payload.get("iat")
            if not issued or int(time.time()) - int(issued) > max_age_seconds:
                return None
        return payload
    except Exception:
        return None


def interval_subtract(base: list[tuple[int, int]], cuts: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Subtract a list of (start, end) integer intervals from another (UTC epoch seconds)."""
    cuts = sorted((s, e) for s, e in cuts if e > s)
    out: list[tuple[int, int]] = []
    for s, e in sorted(base):
        if e <= s:
            continue
        cur = s
        for cs, ce in cuts:
            if ce <= cur or cs >= e:
                continue
            if cs > cur:
                out.append((cur, cs))
            cur = max(cur, ce)
            if cur >= e:
                break
        if cur < e:
            out.append((cur, e))
    return out


def interval_intersect(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    i = j = 0
    a = sorted(a)
    b = sorted(b)
    while i < len(a) and j < len(b):
        s = max(a[i][0], b[j][0])
        e = min(a[i][1], b[j][1])
        if s < e:
            out.append((s, e))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def add_days(dt: datetime, days: float) -> datetime:
    return dt + timedelta(days=days)
