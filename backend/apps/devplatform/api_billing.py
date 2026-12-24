"""Developer usage metering and billing-compatibility endpoints.

GET /api/v1/dev/usage reports observed request totals for the current period.
The response retains legacy quota and billing fields for client compatibility.
Period-close and quota-alert hooks remain registered as compatibility no-ops.
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Sum

from aether_shared.utils import utcnow

from apps.devplatform.models import UsageHour
from apps.devplatform.v1 import dev_route


def _month_window(now=None):
    now = now or utcnow()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt


@dev_route(methods=("GET",), scope="read:usage", group="usage")
def usage_current(request):
    """Current-period usage: totals, per-day series, per-key breakdown.
    Legacy quota fields are included in the response for client compatibility."""
    ctx = request.dev_ctx
    start, end = _month_window()
    qs = UsageHour.objects.filter(org=ctx.org, hour__gte=start, hour__lt=end)
    totals = qs.aggregate(calls=Sum("calls"), errors=Sum("errors"))
    per_day = list(qs.values("hour").annotate(c=Sum("calls")))
    day_series = {}
    for row in per_day:
        day = row["hour"].strftime("%Y-%m-%d")
        day_series[day] = day_series.get(day, 0) + int(row["c"] or 0)
    per_key = list(qs.filter(api_key__isnull=False).values("api_key__key_prefix")
                   .annotate(calls=Sum("calls"), errors=Sum("errors")))
    return {
        "period": {"start": start.isoformat(), "end": end.isoformat(), "label": start.strftime("%Y-%m")},
        "totals": {"calls": int(totals["calls"] or 0), "errors": int(totals["errors"] or 0)},
        "daily": [{"day": d, "calls": c} for d, c in sorted(day_series.items())],
        "per_key": [{"key_prefix": k["api_key__key_prefix"], "calls": int(k["calls"] or 0),
                     "errors": int(k["errors"] or 0)} for k in per_key],
        "quota": {"included_calls": -1, "used_calls": int(totals["calls"] or 0),
                  "period": start.strftime("%Y-%m"), "percent_used": 0,
                  "overage_mode": "none", "metered_calls": 0,
                  "overage_unit_price_micros": 0, "overage_amount_micros": 0,
                  "hard_stop": False},
    }, 200


# ---------------------------------------------------------------------------
# legacy hooks (called by Celery beat) — kept as no-ops
# ---------------------------------------------------------------------------

def close_monthly_period(org) -> dict:
    """Legacy billing hook retained as a no-op for compatibility."""
    return {"period_id": None, "used": 0, "metered": 0, "amount_micros": 0}


def check_quota_alerts(org) -> list[int]:
    """Legacy quota-alert hook retained as a no-op for compatibility."""
    return []
