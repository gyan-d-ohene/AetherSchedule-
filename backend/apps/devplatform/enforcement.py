"""Enforcement: rate limits, quotas, metering, circuit breakers, headers.

Per-credential traffic isolation uses sliding-window buckets (minute and
10-second burst windows). An organization-level ceiling supplements the
credential limits to bound aggregate traffic.

Usage metering records live Redis counters in hourly buckets and flushes them
to `dev_usage_hours` through the Celery task. Legacy quota-mode handlers remain
for schema compatibility; the current Standard profile uses `soft_degrade`.
No payment or billing settlement is performed by this module.

Circuit breakers (feature 92): Redis-backed closed/open/half-open FSM used by
external calendar sync paths; state mirrored to dev_circuit_breakers.
"""
from __future__ import annotations

import base64
import json
import time

from django.http import HttpResponse

from aether_shared.utils import utcnow

from core.ratelimit import rate_limit

from apps.devplatform.errors import error_payload
from apps.devplatform.plans import (
    API_CURRENT_VERSION,
    API_DEPRECATION_WINDOW_DAYS,
    API_MIN_SUPPORTED_VERSION,
    rate_tier_limit,
)

METER_NS = "devmeter"
CB_NS = "devcb"


def _r():
    from core.ratelimit import redis_client

    return redis_client()


def hour_bucket(dt=None) -> str:
    dt = dt or utcnow()
    return dt.strftime("%Y%m%d%H")


def month_bucket(dt=None) -> str:
    dt = dt or utcnow()
    return dt.strftime("%Y%m")


# ---------------------------------------------------------------------------
# rate limiting + headers
# ---------------------------------------------------------------------------

def check_rate_limit(ctx, request) -> dict:
    """Returns {"allowed": bool, "headers": {...}, "payload": error|None}.
    Minute window + burst window, per key, plus org-level ceiling."""
    plan = ctx.plan or {}
    per_minute = int(plan.get("rate_limit_per_minute", 60) or 60)
    burst = int(plan.get("burst_rate_per_10s", 20) or 20)

    if ctx.actor == "connector" and ctx.connector_row is not None:
        tier = ctx.connector_row.rate_tier or "agent"
        if tier == "agent":  # machine-traffic tier: burst-friendly (feature 33)
            per_minute = max(per_minute, 600)
            burst = max(burst, 200)

    if ctx.actor == "api_key" and ctx.key_row is not None:
        override = getattr(ctx.key_row, "rate_tier_override", None)
        if override:
            # Named per-plan tier only (standard/high/burst per plans.py). There
            # is no "unlimited" tier: overrides not valid for the key's plan
            # (e.g. after a downgrade) are ignored and the plan default applies.
            tier_rate = rate_tier_limit(ctx.plan_slug, str(override))
            if tier_rate:
                per_minute = max(per_minute, tier_rate)

    cred_id = ctx.key_id or ctx.connector_id or ctx.token_id or request.path
    minute_ok, remaining, retry = rate_limit(f"{METER_NS}:key:m:{cred_id}", f"{per_minute}/{60}")
    headers = {
        "X-RateLimit-Limit": str(per_minute),
        "X-RateLimit-Remaining": str(max(0, remaining)),
        "X-RateLimit-Reset": str(max(1, retry if not minute_ok else 1)),
    }
    if not minute_ok:
        headers["Retry-After"] = str(max(1, retry))
        return {"allowed": False, "headers": headers,
                "payload": error_payload("rate_limited", details={"scope": "key", "limit_per_minute": per_minute})}
    burst_ok, b_remaining, b_retry = rate_limit(f"{METER_NS}:key:b:{cred_id}", f"{burst}/10")
    headers["X-RateLimit-Burst-Remaining"] = str(max(0, b_remaining))
    if not burst_ok:
        headers["Retry-After"] = str(max(1, b_retry))
        return {"allowed": False, "headers": headers,
                "payload": error_payload("rate_limited", details={"scope": "burst", "limit_per_10s": burst})}

    max_keys = int(plan.get("max_keys", 1) or 1)
    org_rate = int(per_minute * (1 if max_keys < 0 else max_keys) * 1.5)
    org_ok, _rem, org_retry = rate_limit(f"{METER_NS}:org:m:{ctx.org.id}", f"{org_rate}/60")
    if not org_ok:
        headers["Retry-After"] = str(max(1, org_retry))
        return {"allowed": False, "headers": headers,
                "payload": error_payload("rate_limited", details={"scope": "org", "limit_per_minute": org_rate})}
    return {"allowed": True, "headers": headers, "payload": None}


# ---------------------------------------------------------------------------
# metering + quotas
# ---------------------------------------------------------------------------

def meter_call(ctx, endpoint_group: str, status_code: int, duration_ms: int) -> None:
    """Redis live counters: hourly rollup + monthly quota counter."""
    try:
        r = _r()
        hkey = f"{METER_NS}:h:{ctx.org.id}:{hour_bucket()}"
        mkey = f"{METER_NS}:m:{ctx.org.id}:{month_bucket()}"
        pipe = r.pipeline()
        pipe.hincrby(hkey, "calls", 1)
        if status_code >= 400:
            pipe.hincrby(hkey, "errors", 1)
        pipe.expire(hkey, 172_800)  # 48h retention pre-flush
        if int(plan_included(ctx)) != -1:
            pipe.incr(mkey)
            pipe.expire(mkey, 100 * 86_400)
        pipe.execute()
    except Exception:  # noqa: BLE001 — metering must never break the request path
        pass


def plan_included(ctx) -> int:
    return int((ctx.plan or {}).get("included_calls_per_month", 10_000) or 10_000)


def quota_used(org_id: str) -> int:
    try:
        raw = _r().get(f"{METER_NS}:m:{org_id}:{month_bucket()}")
        return int(raw or 0)
    except Exception:  # noqa: BLE001
        return 0


def quota_state(ctx) -> dict:
    included = plan_included(ctx)
    used = quota_used(str(ctx.org.id))
    pct = min(100, round(100 * used / included)) if included > 0 else 0
    return {"included_calls": included, "used_calls": used, "period": month_bucket(),
            "percent_used": pct, "overage_mode": (ctx.plan or {}).get("overage_mode", "hard_stop")}


def check_quota(ctx) -> dict:
    """Returns {"action": "allow"|"block", "degraded": bool, "headers": {...}, "payload": ...}."""
    state = quota_state(ctx)
    included = state["included_calls"]
    mode = state["overage_mode"]
    if included == -1 or state["used_calls"] <= included:
        return {"action": "allow", "degraded": False, "headers": {}, "payload": None, "state": state}
    if mode == "hard_stop":
        return {"action": "block", "degraded": False, "headers": {}, "state": state,
                "payload": error_payload("quota_exceeded", details={"overage_mode": mode, **state})}
    # soft_degrade / overage_billing: continue but flag degradation
    return {"action": "allow", "degraded": True, "headers": {"X-Aether-Degraded": "true"}, "state": state,
            "payload": None if mode == "overage_billing" else None}


def usage_today(org_id: str) -> int:
    try:
        raw = _r().hget(f"{METER_NS}:h:{org_id}:{hour_bucket()}", "calls")
        return int(raw or 0)
    except Exception:  # noqa: BLE001
        return 0


def flush_hour_to_db(org_id: str, bucket: str, calls: int, errors: int, key_id: str | None = None,
                     group: str = "api", mode: str = "live") -> None:
    """Used by the flush task to land Redis counters in dev_usage_hours.
    The parsed bucket hour is stored timezone-aware (UTC) so it matches every
    other datetime column and comparison in the codebase."""
    from datetime import datetime, timezone as _tz

    from apps.devplatform.models import UsageHour

    hour = datetime.strptime(bucket, "%Y%m%d%H")
    hour = hour.replace(tzinfo=_tz.utc) if hour.tzinfo is None else hour
    UsageHour.objects.update_or_create(
        org_id=org_id, api_key_id=key_id, hour=hour, endpoint_group=group, mode=mode,
        defaults={"calls": calls, "errors": errors},
    )


def snapshot_flush_candidates() -> list[dict]:
    """Read all live hour buckets for the flush task (then they are deleted)."""
    out = []
    try:
        r = _r()
        pattern = f"{METER_NS}:h:*"
        for hkey in r.scan_iter(match=pattern, count=200):
            parts = hkey.split(":")
            org_id, bucket = parts[2], parts[3]
            data = r.hgetall(hkey)
            if data:
                out.append({"org_id": org_id, "bucket": bucket,
                            "calls": int(data.get("calls", 0)), "errors": int(data.get("errors", 0))})
    except Exception:  # noqa: BLE001
        pass
    return out


def consume_flush_snapshot(snapshots: list[dict]) -> None:
    try:
        r = _r()
        pipe = r.pipeline()
        for s in snapshots:
            pipe.delete(f"{METER_NS}:h:{s['org_id']}:{s['bucket']}")
        pipe.execute()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# circuit breaker (feature 92)
# ---------------------------------------------------------------------------

def circuit_allows(name: str, failure_threshold: int = 5, open_seconds: int = 30) -> bool:
    """closed -> open after N failures; open -> half_open after cooldown;
    half_open lets ONE probe through."""
    r = _r()
    key = f"{CB_NS}:{name}"
    state = r.hget(key, "state") or "closed"
    if state == "closed":
        return True
    if state == "open":
        opened_ago = time.time() - float(r.hget(key, "opened_at") or 0)
        if opened_ago >= open_seconds:
            if r.hsetnx(key, "probing", "1"):
                r.hset(key, "state", "half_open")
                return True
            return False
        return False
    if state == "half_open":
        return False
    return True


def circuit_record(name: str, ok: bool, failure_threshold: int = 5) -> None:
    r = _r()
    key = f"{CB_NS}:{name}"
    if ok:
        pipe = r.pipeline()
        pipe.hset(key, mapping={"state": "closed", "failures": 0, "probing": "0"})
        pipe.execute()
        _mirror(name, "closed", 0)
        return
    failures = r.hincrby(key, "failures", 1)
    state = r.hget(key, "state") or "closed"
    if state == "half_open" or int(failures) >= failure_threshold:
        pipe = r.pipeline()
        pipe.hset(key, mapping={"state": "open", "opened_at": str(time.time()), "probing": "0"})
        pipe.execute()
        _mirror(name, "open", int(failures))
    else:
        _mirror(name, "closed", int(failures))


def _mirror(name: str, state: str, failures: int) -> None:
    try:
        from apps.devplatform.models import CircuitBreakerState

        row, _ = CircuitBreakerState.objects.get_or_create(name=name, defaults={"state": state, "failures": failures})
        if row.state != state or row.failures != failures:
            row.state, row.failures = state, failures
            if state == "open":
                row.opened_at = utcnow()
            row.save(update_fields=["state", "failures", "opened_at", "updated_at"])
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# response headers
# ---------------------------------------------------------------------------

def apply_standard_headers(response: HttpResponse, ctx, request, rate_headers: dict | None = None,
                           degraded: bool = False) -> HttpResponse:
    response["Aether-Version"] = API_CURRENT_VERSION
    response.setdefault("X-Request-ID", getattr(ctx, "request_id", "") or request.headers.get("X-Request-ID", ""))
    for k, v in (rate_headers or {}).items():
        response[k] = str(v)
    if degraded:
        response["X-Aether-Degraded"] = "true"
    if ctx.actor == "api_key" and getattr(ctx.key_row, "is_trial", False):
        trial_until = getattr(ctx.key_row, "trial_until", None)
        if trial_until:
            response["X-Aether-Trial-Ends"] = trial_until.date().isoformat()
    plan = ctx.plan or {}
    if plan.get("priority_support"):
        response["X-Aether-Priority-Lane"] = "true"
    return response


def version_headers_for(api_version: str | None) -> dict:
    """Deprecation policy (feature 14): old versions get Deprecation + Sunset."""
    if not api_version or api_version == API_CURRENT_VERSION:
        return {}
    if _version_older(api_version, API_CURRENT_VERSION):
        headers = {"Deprecation": f'version="{api_version}"'}
        try:
            from datetime import timedelta

            sunset = utcnow() + timedelta(days=API_DEPRECATION_WINDOW_DAYS)
            headers["Sunset"] = sunset.strftime("%a, %d %b %Y %H:%M:%S GMT")
        except Exception:  # noqa: BLE001
            pass
        return headers
    return {}


def _version_older(a: str, b: str) -> bool:
    """ISO date versions compare lexically ('2025-06-01' < '2026-12-01')."""
    try:
        return a < b
    except Exception:  # noqa: BLE001
        return False


def is_sunset(api_version: str | None) -> bool:
    if not api_version:
        return False
    return _version_older(api_version, API_MIN_SUPPORTED_VERSION)


# ---------------------------------------------------------------------------
# opaque cursors for cursor pagination (feature 12)
# ---------------------------------------------------------------------------

def encode_cursor(value: str) -> str:
    raw = json.dumps({"v": value}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str | None) -> str | None:
    if not cursor:
        return None
    try:
        pad = "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(cursor + pad)
        return json.loads(raw.decode()).get("v")
    except Exception:  # noqa: BLE001
        return None
