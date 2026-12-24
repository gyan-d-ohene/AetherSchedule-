"""AetherSchedule scheduling engine (FastAPI).

Owns: availability, slots, conflict detection, the deterministic CSP solver,
booking concurrency (Redis locks + DB exclusion constraint), holds, waitlist
read paths + claim offers, no-show scoring, SSE live availability. Validates
Django-issued JWTs (kid-aware via the dev_jwt_keys mirror resolver); never
runs migrations.

Error shape: BookingError raised anywhere is rendered ONCE by the handler
below as {"error": {"code", "message", "details"}} — routers never re-wrap it.
"""
from __future__ import annotations

import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.deps import register_kid_resolver
from app.routers import bookings, health, recommendations, resources, slots, stream, waitlist
from app.services.booking_service import BookingError

app = FastAPI(
    title="AetherSchedule Scheduling Engine",
    version="1.0.0",
    description="Availability, slots, solver, booking concurrency.",
    docs_url="/api/v1/sched/docs",
    openapi_url="/api/v1/sched/openapi.json",
)

# 4.1: localhost dev origins only in ENGINE_DEBUG mode — a production engine
# must not send CORS grants to arbitrary local dev servers.
settings = get_settings()
_origins = [settings.site_url]
if settings.engine_debug:
    _origins += ["http://localhost:5173", "http://localhost:8080"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# JWT kid → secret resolver (dev_jwt_keys mirror, 60s cache). Tokens signed by
# rotated keys verify without any extra wiring; unknown kids fall back to the
# static secret chain inside aether_shared.jwt.
register_kid_resolver()


def _sanitize_request_id(raw: str | None) -> str:
    """Echo a client X-Request-ID only when it is safe — ≤64 chars, printable
    ASCII, no CR/LF/tab/space (mirrors backend core.middleware) — else
    generate one."""
    if (
        raw
        and len(raw) <= 64
        and not any(c in raw for c in "\r\n\t ")
        and all(32 <= ord(c) < 127 for c in raw)
    ):
        return raw
    return uuid.uuid4().hex


@app.middleware("http")
async def request_id_header(request: Request, call_next):
    rid = _sanitize_request_id(request.headers.get("X-Request-ID"))
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-ID"] = rid
    response.headers["Server-Timing"] = f"app;dur={round((time.perf_counter() - start) * 1000, 1)}"
    return response


@app.exception_handler(BookingError)
async def booking_error_handler(request: Request, exc: BookingError):
    return JSONResponse(
        status_code=exc.status,
        content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
    )


API = "/api/v1/sched"

# --- Runtime configuration control plane: kill switches and propagation ---
from app import envcontrol as _envcontrol

_envcontrol.register(app)

app.include_router(health.router, prefix=API, tags=["health"])
app.include_router(slots.router, prefix=API, tags=["slots"])
app.include_router(bookings.router, prefix=API, tags=["bookings"])
app.include_router(waitlist.router, prefix=API, tags=["waitlist"])
app.include_router(recommendations.router, prefix=API, tags=["recommendations"])
app.include_router(resources.router, prefix=API, tags=["resources"])
app.include_router(stream.router, prefix=API, tags=["stream"])


@app.get("/")
def root():
    return {"service": "aether-engine", "docs": f"{API}/docs"}


@app.get("/healthz")
def healthz_root_alias():
    """Root-level alias so any orchestrator probing :8001/healthz gets a real
    liveness answer (same payload as /api/v1/sched/healthz)."""
    from app.routers.health import healthz

    return healthz()
