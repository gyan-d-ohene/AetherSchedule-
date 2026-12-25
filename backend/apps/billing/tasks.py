"""Billing Celery tasks — credit expiry + reconciliation."""
from __future__ import annotations

import logging

from config.celery import app

log = logging.getLogger("aether.billing.tasks")


@app.task(name="billing.expire_credits")
def expire_credits() -> int:
    """Expire AI credit packs past their cycle end (credits never roll over)."""
    from apps.billing.usage import expire_stale_credits

    n = expire_stale_credits()
    if n:
        log.info("expired %s ai credit packs", n)
    return n


@app.task(name="billing.daily_usage_digest")
def daily_usage_digest() -> dict:
    """BI digest: platform-wide AI consumption for the last 24h (admin BI feed)."""
    from datetime import timedelta

    from django.db.models import Sum
    from django.db.models.functions import TruncDate

    from aether_shared.utils import utcnow

    from apps.billing.models import AiUsageLog

    start = (utcnow() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (AiUsageLog.objects.filter(created_at__gte=start)
            .annotate(day=TruncDate("created_at")).values("day", "surface")
            .annotate(tokens=Sum("total_tokens")).order_by("day"))
    digest = [{"day": str(r["day"]), "surface": r["surface"], "tokens": int(r["tokens"] or 0)}
              for r in rows]
    log.info("ai usage digest rows=%s", len(digest))
    return {"rows": digest}
