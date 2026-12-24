"""Per-IP fixed-window rate limiting backed by Redis (INCR + EXPIRE).

Used by public write surfaces (holds, bookings, waitlist join/claim, slot-view
capture) and the SSE endpoint. Redis outages fail OPEN with a server-side
warning: abuse protection must never take the booking pipeline down (the DB
exclusion constraint stays the authoritative guarantee).
"""
from __future__ import annotations

import logging
import time

from aether_shared.net import client_ip

log = logging.getLogger("aether.ratelimit")

_client = None


def redis_sync():
    """Lazily-built synchronous Redis client for rate limits / counters /
    captcha consumption. Safe to call from sync routes and worker threads."""
    global _client
    if _client is None:
        import redis as redislib

        from app.config import get_settings

        _client = redislib.Redis.from_url(
            get_settings().redis_url,
            decode_responses=False,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
    return _client


def request_ip(request) -> str:
    """Proxy-aware client IP for a Starlette request (X-Real-IP / XFF last
    hop via aether_shared.net.client_ip, falling back to the ASGI peer)."""
    headers = dict(request.headers)
    client = getattr(request, "scope", {}).get("client") if hasattr(request, "scope") else None
    if client:
        headers["remote-addr"] = str(client[0])
    return client_ip(headers) or "unknown"


def rate_limit(key: str, limit: int, window_seconds: int) -> bool:
    """Fixed-window limiter. True = allowed, False = over the limit."""
    try:
        r = redis_sync()
        bucket = int(time.time()) // max(1, window_seconds)
        k = f"rl:{key}:{bucket}"
        pipe = r.pipeline()
        pipe.incr(k)
        pipe.expire(k, window_seconds + 1)
        count = int(pipe.execute()[0])
        return count <= limit
    except Exception as exc:  # noqa: BLE001
        log.warning("rate limit skipped (redis unavailable): %s", type(exc).__name__)
        return True


def limit_ip(request, bucket: str, limit: int, window_seconds: int) -> bool:
    """Rate-limit by client IP within a named bucket (e.g. 'holds')."""
    return rate_limit(f"{bucket}:{request_ip(request)}", limit, window_seconds)


def counter_inc(key: str, ttl_seconds: int) -> int:
    """INCR with a TTL refresh (SSE concurrent-connection counting)."""
    try:
        r = redis_sync()
        pipe = r.pipeline()
        pipe.incr(key)
        pipe.expire(key, ttl_seconds)
        return int(pipe.execute()[0])
    except Exception as exc:  # noqa: BLE001
        log.warning("counter_inc skipped (redis unavailable): %s", type(exc).__name__)
        return 0


def counter_dec(key: str) -> None:
    """Decrement a counter, floored at zero; best effort."""
    try:
        r = redis_sync()
        value = r.decr(key)
        if value < 0:
            r.delete(key)
    except Exception as exc:  # noqa: BLE001
        log.debug("counter_dec skipped (redis unavailable): %s", type(exc).__name__)
