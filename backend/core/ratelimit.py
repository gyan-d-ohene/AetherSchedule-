"""Redis sliding-window rate limiting (ZSET based), shared by Django and Celery."""
from __future__ import annotations

import logging
import os
import time
from typing import Tuple

import redis as redislib

log = logging.getLogger("aether.ratelimit")

_client: redislib.Redis | None = None


def redis_client() -> redislib.Redis:
    global _client
    if _client is None:
        _client = redislib.Redis.from_url(
            os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
            decode_responses=True,
        )
    return _client


def parse_limit(spec: str) -> Tuple[int, int]:
    """'30/300' -> (30, 300)."""
    limit, _, window = spec.partition("/")
    return int(limit), int(window)


def rate_limit(key: str, spec: str) -> Tuple[bool, int, int]:
    """Sliding window. Returns (allowed, remaining, retry_after_seconds).

    The decision is computed BEFORE recording the request: rejected attempts
    are not re-added to the window, otherwise sustained retries would keep the
    window full forever and lock legitimate users out (self-perpetuating 429).
    Rejected hits are counted in a separate short-lived counter so operators
    can still observe abuse pressure.

    Availability note: when the rate-limit store (Redis) is unreachable the
    limiter fails OPEN with a logged warning. A cache outage must degrade to
    "no app-level limiting" rather than take the API down (nginx edge limits
    still apply); test/CI runs without Redis take the same path."""
    limit, window = parse_limit(spec)
    try:
        r = redis_client()
        now = time.time()
        zkey = f"rl:{key}"
        pipe = r.pipeline()
        pipe.zremrangebyscore(zkey, 0, now - window)
        pipe.zcard(zkey)
        _, count = pipe.execute()
    except Exception as exc:  # noqa: BLE001 — Redis down / CI without Redis
        log.warning("rate-limit store unavailable, failing open: %s", exc)
        return True, limit, 0
    allowed = count < limit
    if allowed:
        pipe = r.pipeline()
        pipe.zadd(zkey, {f"{now}:{os.urandom(4).hex()}": now})
        pipe.zremrangebyscore(zkey, 0, now - window)
        pipe.expire(zkey, window + 5)
        pipe.execute()
        return True, max(0, limit - count - 1), 0
    # rejected: record only for observability, on a separate key
    try:
        r.zadd(f"rlrej:{key}", {f"{now}:{os.urandom(4).hex()}": now})
        r.zremrangebyscore(f"rlrej:{key}", 0, now - window)
        r.expire(f"rlrej:{key}", window + 5)
    except Exception:
        pass
    retry_after = 1
    try:
        oldest = r.zrange(zkey, 0, 0, withscores=True)
        if oldest:
            retry_after = int(window - (now - float(oldest[0][1]))) or 1
    except Exception:
        pass
    return False, 0, max(1, retry_after)
