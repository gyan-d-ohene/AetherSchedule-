"""Redis distributed locks (redlock-style, single-instance safe) used to
serialize concurrent booking attempts for the same host/resource/event-type.
The DB exclusion constraint remains the authoritative final guarantee.

TTL is 30s by default and every lock holder runs a heartbeat that re-extends
the TTL (token-checked compare-and-extend) while the critical section runs,
so slow DB transactions under load can no longer outlive the lock and let a
second writer in.
"""
from __future__ import annotations

import asyncio
import os
import time
import uuid
from contextlib import asynccontextmanager

from app.pubsub import redis_async

LOCK_TTL_MS = 30_000           # long enough for a booking transaction + outbox
HEARTBEAT_INTERVAL_FACTOR = 3  # extend every ttl/3


class LockNotAcquired(Exception):
    pass


# compare-and-extend: extend only when we still own the key (token matches)
_EXTEND_LUA = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('pexpire', KEYS[1], ARGV[2]) else return 0 end"
)


async def extend_lock(key: str, token: str, ttl_ms: int = LOCK_TTL_MS) -> bool:
    """Extend a held lock's TTL when (and only when) `token` still owns it.
    Returns True when the extension took effect."""
    r = redis_async()
    return bool(await r.eval(_EXTEND_LUA, 1, key, token, ttl_ms))


class DistributedLock:
    """Async context manager acquiring all keys (SET NX PX) with retry."""

    def __init__(self, keys: list[str], ttl_ms: int = LOCK_TTL_MS, timeout_ms: int = 4_000):
        self.keys = keys
        self.ttl_ms = ttl_ms
        self.timeout_ms = timeout_ms
        self.token = uuid.uuid4().hex  # acquisition token: who owns the keys
        self.acquired: list[str] = []

    async def acquire(self) -> None:
        r = redis_async()
        deadline = time.monotonic() + self.timeout_ms / 1000
        while time.monotonic() < deadline:
            for key in self.keys:
                if key in self.acquired:
                    continue
                ok = await r.set(key, self.token, nx=True, px=self.ttl_ms)
                if ok:
                    self.acquired.append(key)
            if len(self.acquired) == len(self.keys):
                return
            await asyncio.sleep(0.05)
        await self.release()
        raise LockNotAcquired(f"could not acquire locks: {self.keys}")

    async def extend(self) -> bool:
        """Re-extend every held key while this holder still owns it."""
        r = redis_async()
        ok = True
        for key in self.acquired:
            owned = await r.eval(_EXTEND_LUA, 1, key, self.token, self.ttl_ms)
            ok = ok and bool(owned)
        return ok

    async def release(self) -> None:
        r = redis_async()
        for key in self.acquired:
            # release only if we still own it (token check via Lua for atomicity)
            lua = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
            await r.eval(lua, 1, key, self.token)
        self.acquired = []


@asynccontextmanager
async def booking_locks(host_user_id: str | None, resource_ids: list[str] | None, event_type_id: str | None = None):
    """Serialize concurrent bookings per host + per resource + per event type.

    A heartbeat task re-extends every held lock every ttl/3 for as long as the
    critical section runs; it is cancelled on exit (release is unconditional
    via the token-checked delete)."""
    keys = []
    if host_user_id:
        keys.append(f"lock:host:{host_user_id}")
    for rid in resource_ids or []:
        keys.append(f"lock:res:{rid}")
    if event_type_id:
        keys.append(f"lock:et:{event_type_id}")
    lock = DistributedLock(keys)
    await lock.acquire()

    async def _heartbeat():
        try:
            while True:
                await asyncio.sleep(max(0.05, lock.ttl_ms / 1000 / HEARTBEAT_INTERVAL_FACTOR))
                await lock.extend()
        except asyncio.CancelledError:
            raise

    task = asyncio.create_task(_heartbeat())
    try:
        yield lock
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        await lock.release()
