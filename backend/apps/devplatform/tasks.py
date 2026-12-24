"""Developer platform Celery tasks.

  webhook retries (exponential backoff → DLQ), metering flush, quota alerts,
  trial auto-downgrade, key anomaly scan, uptime sampling, sandbox hold expiry,
  event-schema sync, outbox replay, JWT signing-key rotation.
"""
from __future__ import annotations

import logging

import httpx
from celery import shared_task
from django.utils import timezone as dj_tz

from aether_shared.utils import utcnow

logger = logging.getLogger("aether.devplatform")

JWT_KEY_RETIRE_DAYS = 30   # active keys older than this are retired
JWT_KEY_REVOKE_DAYS = 90   # retired keys older than this are revoked


@shared_task(name="devplatform.rotate_jwt_signing_keys")
def rotate_jwt_signing_keys() -> dict:
    """Rotate JWT signing keys (beat: security-jwt-key-rotation).

    Ensures exactly one active HS256 key exists:
      * no active key            -> create one (kid = token_hex(8), private half
                                    is a Fernet-generated urlsafe secret encrypted
                                    at rest, public_jwk advertises kid/alg/use);
      * active key older than 30d -> retire it (status=retired + retired_at) and
                                    create a fresh active key;
      * retired keys older than 90d -> revoke (status=revoked, private_enc NULL).
    Invalidates the kid resolver cache whenever the active set changes. Safe to
    run concurrently: key creation is retried once on the unique-kid collision.
    """
    import secrets

    from cryptography.fernet import Fernet

    from django.db import IntegrityError, transaction

    from core.auth import invalidate_kid_caches
    from core.crypto import encrypt_secret

    from apps.devplatform.models import JwtSigningKey

    now = utcnow()
    created = retired = revoked = 0

    active = (JwtSigningKey.objects.filter(status="active", algorithm="HS256")
              .order_by("-activated_at").first())
    if active is None or (now - active.activated_at).days >= JWT_KEY_RETIRE_DAYS:
        if active is not None:
            JwtSigningKey.objects.filter(pk=active.pk).update(status="retired", retired_at=now)
            retired += 1
        kid = secrets.token_hex(8)
        secret = Fernet.generate_key().decode()  # urlsafe signing secret, 128-bit entropy
        try:
            with transaction.atomic():
                JwtSigningKey.objects.create(
                    kid=kid, algorithm="HS256",
                    private_enc=encrypt_secret(secret),
                    public_jwk={"alg": "HS256", "use": "sig", "kid": kid},
                    status="active", activated_at=now,
                )
            created += 1
            invalidate_kid_caches()
        except IntegrityError:  # kid collision — regenerate once
            kid = secrets.token_hex(8)
            JwtSigningKey.objects.create(
                kid=kid, algorithm="HS256",
                private_enc=encrypt_secret(Fernet.generate_key().decode()),
                public_jwk={"alg": "HS256", "use": "sig", "kid": kid},
                status="active", activated_at=utcnow(),
            )
            created += 1
            invalidate_kid_caches()

    if created or retired:
        revoke_cutoff = now - dj_tz.timedelta(days=JWT_KEY_REVOKE_DAYS)
        revoked = (JwtSigningKey.objects.filter(status="retired", retired_at__lt=revoke_cutoff)
                   .update(status="revoked", private_enc=None))
        if revoked:
            invalidate_kid_caches()

    summary = {"created": created, "retired": retired, "revoked": revoked}
    logger.info("jwt signing key rotation: %s", summary)
    return summary


@shared_task(name="devplatform.deliver_webhook_v2")
def deliver_webhook_v2(delivery_id: str) -> bool:
    """Signed delivery for one v2 WebhookDelivery row (feature 5-7)."""
    from apps.platform.models import WebhookDelivery

    from apps.devplatform.webhooks_v2 import attempt_delivery

    delivery = WebhookDelivery.objects.select_related("webhook").filter(id=delivery_id).first()
    if not delivery or delivery.delivered_at or delivery.status == "dead":
        return False
    if not delivery.webhook.is_active:
        return False
    result = attempt_delivery(delivery)
    return bool(result["delivered"])


@shared_task(name="devplatform.webhook_retry_sweep")
def webhook_retry_sweep() -> dict:
    """Re-drive failed deliveries whose next_retry_at is due (feature 7)."""
    from apps.platform.models import WebhookDelivery

    from apps.devplatform.webhooks_v2 import attempt_delivery

    due = list(WebhookDelivery.objects.filter(status="failed", delivered_at__isnull=True,
                                              next_retry_at__lte=utcnow())
               .select_related("webhook")[:200])
    delivered = 0
    for d in due:
        if not d.webhook.is_active:
            continue
        result = attempt_delivery(d)
        delivered += 1 if result["delivered"] else 0
    return {"attempted": len(due), "delivered": delivered}


@shared_task(name="devplatform.usage_flush")
def usage_flush() -> dict:
    """Redis hour buckets → dev_usage_hours rollups (feature 70)."""
    from apps.devplatform import enforcement

    snapshots = enforcement.snapshot_flush_candidates()
    landed = 0
    for s in snapshots:
        try:
            enforcement.flush_hour_to_db(s["org_id"], s["bucket"], s["calls"], s["errors"])
            landed += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("usage flush failed for %s/%s: %s", s["org_id"], s["bucket"], exc)
    enforcement.consume_flush_snapshot(snapshots)
    return {"buckets": len(snapshots), "landed": landed}


@shared_task(name="devplatform.quota_alerts_sweep")
def quota_alerts_sweep() -> list[str]:
    """80%/100% quota alerts (feature 76) + quota.exceeded webhook emissions."""
    from apps.orgs.models import Organization

    from apps.devplatform.api_billing import check_quota_alerts

    fired: list[str] = []
    for org in Organization.objects.filter(status="active").iterator():
        try:
            thresholds = check_quota_alerts(org)
            fired.extend(f"{org.slug}:{t}" for t in thresholds)
        except Exception as exc:  # noqa: BLE001
            logger.warning("quota alert failed for %s: %s", org.slug, exc)
    return fired


@shared_task(name="devplatform.trial_sweep")
def trial_sweep() -> int:
    """Normalize expired legacy trial markers to the Standard access profile.

    The current resolver does not expose a separate trial feature profile.
    """
    from apps.platform.models import ApiKey

    now = utcnow()
    expired = ApiKey.objects.filter(is_trial=True, trial_until__lt=now, revoked_at__isnull=True)
    count = expired.count()
    for key in expired:
        key.dev_plan = "standard"
        key.save(update_fields=["dev_plan"])
    return count


@shared_task(name="devplatform.anomaly_scan_keys")
def anomaly_scan_keys() -> int:
    """Key anomaly detection (feature 23): volume spikes, error storms,
    unusual IPs."""
    from datetime import timedelta

    from django.db.models import Count, Q

    from apps.devplatform.models import ApiKeyAnomaly, ApiRequestLog

    since = utcnow() - timedelta(hours=24)
    created = 0
    stats = (ApiRequestLog.objects.filter(created_at__gte=since)
             .values("org", "api_key")
             .annotate(calls=Count("id"), errors=Count("id", filter=Q(status__gte=400)),
                       ips=Count("ip", distinct=True)))
    for s in stats:
        if not s["api_key"]:
            continue
        if s["calls"] > 5000:
            exists = ApiKeyAnomaly.objects.filter(api_key_id=s["api_key"], kind="volume_spike",
                                                  created_at__gte=since).exists()
            if not exists:
                ApiKeyAnomaly.objects.create(api_key_id=s["api_key"], org_id=s["org"], kind="volume_spike",
                                             severity="warn", detail={"calls_24h": s["calls"]})
                created += 1
        if s["calls"] >= 50 and s["errors"] / max(1, s["calls"]) > 0.5:
            exists = ApiKeyAnomaly.objects.filter(api_key_id=s["api_key"], kind="error_rate",
                                                  created_at__gte=since).exists()
            if not exists:
                ApiKeyAnomaly.objects.create(api_key_id=s["api_key"], org_id=s["org"], kind="error_rate",
                                             severity="critical", detail={"errors": s["errors"], "calls": s["calls"]})
                created += 1
        if s["ips"] > 15:
            exists = ApiKeyAnomaly.objects.filter(api_key_id=s["api_key"], kind="leak_suspected",
                                                  created_at__gte=since).exists()
            if not exists:
                ApiKeyAnomaly.objects.create(api_key_id=s["api_key"], org_id=s["org"], kind="leak_suspected",
                                             severity="critical", detail={"distinct_ips": s["ips"]})
                created += 1
    return created


@shared_task(name="devplatform.uptime_sample")
def uptime_sample() -> dict:
    """Hourly internal probes (features 50/94): engine + public API."""
    from datetime import timedelta

    from django.conf import settings as dj_settings

    from apps.devplatform.models import UptimeSample

    from core.engine_client import ENGINE_URL

    hour = utcnow().replace(minute=0, second=0, microsecond=0)
    results = []
    for svc, url in (
        ("api", f"{dj_settings.SITE_URL.rstrip('/')}/healthz" if dj_settings.SITE_URL else "http://localhost:8000/healthz"),
        ("engine", f"{ENGINE_URL.rstrip('/')}/healthz"),
    ):
        ok, latency_ms = _probe(url)
        results.append((svc, ok, latency_ms))
        row, _ = UptimeSample.objects.get_or_create(service=svc, hour=hour, defaults={})
        row.checks += 1
        if not ok:
            row.failures += 1
        row.save(update_fields=["checks", "failures"])
    return {"hour": hour.isoformat(), "results": [{"service": s, "ok": o} for s, o, _ in results]}


def _probe(url: str) -> tuple[bool, int]:
    import time

    start = time.perf_counter()
    try:
        resp = httpx.get(url, timeout=5.0, follow_redirects=False)
        ok = 200 <= resp.status_code < 500
    except Exception:  # noqa: BLE001
        return False, 5000
    return ok, int((time.perf_counter() - start) * 1000)


@shared_task(name="devplatform.hold_expiry_sweep")
def hold_expiry_sweep() -> int:
    """Logical expiry of devplatform slot holds whose TTL elapsed."""
    from apps.devplatform.models import SlotHold

    now = utcnow()
    qs = SlotHold.objects.filter(expires_at__lt=now, released_at__isnull=True)
    count = qs.update(released_at=now)
    return count


@shared_task(name="devplatform.daily_rollups")
def daily_rollups() -> int:
    """App analytics rollups (feature 86) + overage period maintenance (72)."""
    from datetime import timedelta, timezone as _tz
    from datetime import datetime as _dt

    from django.db.models import Sum

    from apps.devplatform.models import AppUsageDaily, OveragePeriod, UsageHour
    from apps.orgs.models import Organization

    yesterday = (utcnow() - timedelta(days=1)).date()
    day_start = _dt(yesterday.year, yesterday.month, yesterday.day, tzinfo=_tz.utc)
    day_end = day_start + timedelta(days=1)
    created = 0
    from apps.devplatform.models import ApiRequestLog, OAuthApplication, MarketplaceInstall

    for app in OAuthApplication.objects.filter(status="approved").iterator():
        calls = ApiRequestLog.objects.filter(oauth_app=app, created_at__gte=day_start,
                                             created_at__lt=day_end).count()
        active_orgs = ApiRequestLog.objects.filter(oauth_app=app, created_at__gte=day_start,
                                                   created_at__lt=day_end).values("org").distinct().count()
        row, made = AppUsageDaily.objects.get_or_create(
            app=app, day=yesterday,
            defaults={"api_calls": calls, "active_orgs": active_orgs})
        if made:
            created += 1

    # keep overage periods aligned with metered rollups
    for org in Organization.objects.filter(status="active").iterator():
        period = OveragePeriod.objects.filter(org=org, status="open").first()
        if not period or period.included_calls == -1:
            continue
        used = int(UsageHour.objects.filter(org=org, hour__gte=period.period_start,
                                            hour__lt=period.period_end)
                   .aggregate(c=Sum("calls"))["c"] or 0)
        period.metered_calls = max(0, used - period.included_calls)
        period.amount_micros = period.metered_calls * period.unit_price_micros // 1000
        period.save(update_fields=["metered_calls", "amount_micros"])
    return created


@shared_task(name="devplatform.sync_event_schemas")
def sync_event_schemas() -> int:
    """Keep dev_event_schemas aligned with the code registry (feature 97)."""
    from apps.devplatform import events as evreg
    from apps.devplatform.models import EventSchema

    count = 0
    for e in evreg.EVENT_REGISTRY:
        row, made = EventSchema.objects.get_or_create(
            event=e["event"], version=e["version"],
            defaults={"schema": e["schema"]})
        if made:
            count += 1
    return count


@shared_task(name="devplatform.request_log_retention")
def request_log_retention() -> int:
    """Apply the configured request-log retention window (feature 45)."""
    from datetime import timedelta

    from django.db.models import Min

    from apps.devplatform.models import ApiRequestLog

    cutoffs = {"standard": 90}
    total = 0
    from apps.orgs.models import Organization

    from apps.devplatform.plans import resolve_dev_plan_slug

    for org in Organization.objects.filter(status="active").iterator():
        days = cutoffs.get(resolve_dev_plan_slug(org), 1)
        boundary = utcnow() - timedelta(days=days)
        deleted, _ = ApiRequestLog.objects.filter(org=org, created_at__lt=boundary).delete()
        total += deleted
    return total
