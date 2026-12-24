"""Redis pub/sub — live availability events broadcast to open booking pages.

Publishing uses a dedicated SYNCHRONOUS redis client: slot-change notifications
originate from sync service code running in worker threads (asyncio.to_thread),
where creating/tearing down an event loop per publish is wasteful and fragile.

The loop-keyed async client cache remains ONLY for the SSE subscriber
(routers/stream.py): asyncio redis clients bind their connections to the loop
that created them, so a per-loop cache is required there.
"""
from __future__ import annotations

import asyncio
import json
import os

import redis
import redis.asyncio as aredis

_async_clients: dict[int, aredis.Redis] = {}
_sync_client: redis.Redis | None = None


def redis_async() -> aredis.Redis:
    """Call from within a running loop; returns that loop's async client.
    (SSE subscriber + async distributed locks only — publishing is sync.)"""
    loop = asyncio.get_running_loop()
    key = id(loop)
    client = _async_clients.get(key)
    if client is None:
        client = aredis.Redis.from_url(
            os.environ.get("REDIS_URL", "redis://localhost:6379/0"), decode_responses=True
        )
        _async_clients[key] = client
    return client


def redis_publisher() -> redis.Redis:
    """Synchronous publisher client — safe from sync code / worker threads,
    no event loop involved. Loop affinity does not apply to sync clients."""
    global _sync_client
    if _sync_client is None:
        _sync_client = redis.Redis.from_url(
            os.environ.get("REDIS_URL", "redis://localhost:6379/0"), decode_responses=False
        )
    return _sync_client


def channel_for(event_type_id: str) -> str:
    return f"aether:events:et:{event_type_id}"


def publish_sync(event_type_id: str, org_id: str, kind: str) -> bool:
    """Publish a slots-changed notification (synchronous, best-effort).
    Returns True when delivered; the DB stays authoritative either way."""
    payload = json.dumps({"kind": kind, "event_type_id": event_type_id, "org_id": org_id})
    try:
        redis_publisher().publish(channel_for(event_type_id), payload)
        return True
    except Exception:  # noqa: BLE001
        return False  # availability updates are best-effort


async def subscribe(event_type_id: str):
    r = redis_async()
    pubsub = r.pubsub()
    await pubsub.subscribe(channel_for(event_type_id))
    return pubsub
