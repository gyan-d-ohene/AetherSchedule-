"""SSE stream — live availability updates for open booking pages (Redis pub/sub).

Per-IP concurrency cap (5, best-effort via a Redis counter with TTL): holding
SSE connections open is a cheap DoS vector otherwise. The counter is
incremented on connect and decremented on disconnect; Redis outages degrade
to unlimited rather than breaking the stream.

The hop-by-hop `Connection: keep-alive` header is NOT set — framing headers
like that are managed by the HTTP layer, not by application code.
"""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.pubsub import subscribe
from app.services.rate_limit import counter_dec, counter_inc, request_ip

router = APIRouter()

MAX_CONCURRENT_PER_IP = 5
COUNTER_TTL_SECONDS = 300  # self-healing TTL in case a client vanishes mid-count


@router.get("/stream/{event_type_id}")
async def stream_slots(event_type_id: str, request: Request):
    """Server-Sent Events: emits `slots-changed` whenever bookings change for
    the event type. Nginx proxies this route with buffering disabled."""

    ip = request_ip(request)
    key = f"sse:conn:{ip}"
    current = counter_inc(key, COUNTER_TTL_SECONDS)
    if current and current > MAX_CONCURRENT_PER_IP:
        counter_dec(key)
        return StreamingResponse(
            iter([f"event: error\ndata: {json.dumps({'code': 'too_many_connections'})}\n\n"]),
            media_type="text/event-stream",
            status_code=429,
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def event_source():
        pubsub = await subscribe(event_type_id)
        try:
            yield ": connected\n\n"
            while True:
                msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                if msg and msg.get("data"):
                    data = msg["data"]
                    if isinstance(data, (bytes, bytearray)):
                        data = data.decode()
                    yield f"event: slots-changed\ndata: {json.dumps({'raw': data})}\n\n"
                else:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            try:
                await pubsub.unsubscribe()
                await pubsub.close()
            except Exception:  # noqa: BLE001 — teardown is best-effort
                pass
            counter_dec(key)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
