"""AI usage accounting + entitlement resolution — the transparency engine.

Everything the Directives call for lives here:
  * record_usage()        — every DeepSeek call is logged (AiUsageLog)
  * resolve_business_org  — the caller's business org (owner or admin membership)
  * check_ai_access()     — the gate: tier → allowance → credits → verdict
  * usage_snapshot()      — real-time consumption, remaining, warning level,
                            projected exhaustion date, trends (daily/weekly)

Warning levels (Directive 6): none → yellow (≥75%) → orange (≥90%) →
blocked (100%). The AI NEVER silently fails: every negative verdict carries
the exact usage state plus upgrade/top-up actions.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.conf import settings
from django.db.models import Sum
from django.db.models.functions import TruncDate

from aether_shared.utils import utcnow

from apps.billing.models import AiCreditPack, AiUsageLog, Subscription
from apps.billing.tiers import tier_ai_enabled, tier_tokens

log = logging.getLogger("aether.billing")


# --------------------------------------------------------------------------------------
# org resolution
# --------------------------------------------------------------------------------------

def resolve_business_org(user):
    """The user's business org: owned org first, then org_admin membership.

    Consumers ("Me" side) own no org → None → no AI, no business features."""
    if user is None or user.pk is None:
        return None
    from apps.orgs.models import Membership, Organization

    org = Organization.objects.filter(owner=user, deleted_at__isnull=True).first() if hasattr(
        Organization, "deleted_at") else Organization.objects.filter(owner=user).first()
    if org:
        return org
    m = Membership.objects.filter(user=user, status="active", role="org_admin") \
        .select_related("org").first()
    return m.org if m else None


def get_or_create_subscription(org) -> Subscription:
    sub, _ = Subscription.objects.get_or_create(org=org)
    return sub


# --------------------------------------------------------------------------------------
# usage recording + aggregation
# --------------------------------------------------------------------------------------

def record_usage(*, org=None, user=None, surface: str, model: str = "",
                 prompt_tokens: int = 0, completion_tokens: int = 0,
                 latency_ms: int = 0, conversation_id: str = "",
                 message_id: str = "", credit_pack=None) -> AiUsageLog:
    """Append one usage row. Internal surfaces (cc_agent, scan_review, bots)
    pass no org/user — they are platform-operated and land in the admin BI."""
    total = max(0, int(prompt_tokens)) + max(0, int(completion_tokens))
    row = AiUsageLog.objects.create(
        org=org, user=user, surface=surface, model=model[:64],
        prompt_tokens=max(0, int(prompt_tokens)),
        completion_tokens=max(0, int(completion_tokens)),
        total_tokens=total, latency_ms=max(0, int(latency_ms)),
        conversation_id=str(conversation_id or "")[:64],
        message_id=str(message_id or "")[:64],
        credit_pack=credit_pack,
    )
    return row


def _month_window(now=None) -> tuple:
    now = now or utcnow()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt


def month_usage_tokens(org) -> int:
    start, end = _month_window()
    agg = AiUsageLog.objects.filter(org=org, created_at__gte=start, created_at__lt=end) \
        .aggregate(total=Sum("total_tokens"))
    return int(agg["total"] or 0)


def month_usage_calls(org) -> int:
    start, end = _month_window()
    return AiUsageLog.objects.filter(org=org, created_at__gte=start, created_at__lt=end).count()


def active_credit_balance(org) -> int:
    """Sum of remaining credits across active, non-expired packs (units of 1k)."""
    now = utcnow()
    packs = AiCreditPack.objects.filter(org=org, status="active", credits_remaining__gt=0) \
        .exclude(expires_at__lt=now)
    return int(packs.aggregate(s=Sum("credits_remaining"))["s"] or 0)


def consume_credit(org) -> AiCreditPack | None:
    """Consume one 1k-request credit for an over-limit call. FIFO on expiry."""
    now = utcnow()
    pack = AiCreditPack.objects.filter(org=org, status="active", credits_remaining__gt=0) \
        .exclude(expires_at__lt=now).order_by("expires_at", "created_at").first()
    if not pack:
        return None
    pack.credits_remaining -= 1
    if pack.credits_remaining <= 0:
        pack.status = "expired"
    pack.save(update_fields=["credits_remaining", "status", "updated_at"])
    return pack


def expire_stale_credits() -> int:
    """Celery beat: expire packs past their cycle end (credits never roll over)."""
    now = utcnow()
    qs = AiCreditPack.objects.filter(status="active", expires_at__lt=now)
    count = qs.count()
    qs.update(status="expired")
    return count


# --------------------------------------------------------------------------------------
# the gate
# --------------------------------------------------------------------------------------

def check_ai_access(user) -> dict:
    """Single AI gate used by middleware AND views. Verdict dict:
      allowed      — bool
      code         — ok | business_account_required | subscription_required |
                     ai_limit_reached
      warning      — none | yellow | orange | blocked
      usage        — snapshot dict (always present; never silently fail)
    """
    snapshot = usage_snapshot(user)
    if snapshot["org"] is None:
        return {"allowed": False, "code": "business_account_required", "warning": "blocked",
                "usage": snapshot}
    if snapshot["tier"] == "free" or not tier_ai_enabled(snapshot["tier"]):
        return {"allowed": False, "code": "subscription_required", "warning": "blocked",
                "usage": snapshot}
    if snapshot["tokens_month"] == -1:  # unlimited (enterprise)
        return {"allowed": True, "code": "ok", "warning": "none", "usage": snapshot}
    if snapshot["used_tokens"] < snapshot["tokens_month"]:
        return {"allowed": True, "code": "ok", "warning": snapshot["warning_level"],
                "usage": snapshot}
    # over the monthly allowance — purchased credits absorb the overflow
    if snapshot["credits_remaining"] > 0:
        pack = consume_credit(snapshot["org"])
        if pack:
            snapshot["credits_remaining"] = active_credit_balance(snapshot["org"])
            snapshot["credit_pack_id"] = str(pack.id)
            snapshot["note"] = "Charged to purchased AI credits (top-up)."
            return {"allowed": True, "code": "ok", "warning": "orange", "usage": snapshot}
    return {"allowed": False, "code": "ai_limit_reached", "warning": "blocked", "usage": snapshot}


# --------------------------------------------------------------------------------------
# transparency snapshot (web dashboard + mobile Business tab)
# --------------------------------------------------------------------------------------

def usage_snapshot(user, org=None) -> dict:
    """The real-time consumption payload rendered in the usage dashboard and
    warning banners. Includes projected exhaustion + trends for self-regulation."""
    org = org or resolve_business_org(user)
    base = {
        "org": None, "tier": "free", "ai_enabled": False,
        "tokens_month": 0, "used_tokens": 0, "remaining_tokens": 0,
        "used_pct": 0.0, "warning_level": "blocked",
        "credits_remaining": 0, "projected_exhaustion": None,
        "period_start": None, "period_end": None,
        "daily_trend": [], "weekly_trend": [],
        "upgrade_url": (getattr(settings, "FRONTEND_URL", "") or "") + "/pricing",
        "topup_url": (getattr(settings, "FRONTEND_URL", "") or "") + "/pricing?topup=1",
        "topup_unit_price_per_1k": float(getattr(settings, "AI_TOPUP_UNIT_PRICE_PER_1K", 0.05)),
    }
    if org is None:
        base["message"] = ("AI is available on business accounts. Verify your business "
                           "account on the web and pick a plan to unlock the assistant.")
        return base

    sub = get_or_create_subscription(org)
    start, end = _month_window()
    used = month_usage_tokens(org)
    limit = tier_tokens(sub.tier)
    credits = active_credit_balance(org)

    snap = {**base,
            "org": org.slug, "tier": sub.tier, "ai_enabled": tier_ai_enabled(sub.tier),
            "tokens_month": limit, "used_tokens": used,
            "credits_remaining": credits,
            "period_start": start.isoformat(), "period_end": end.isoformat()}
    if limit == -1:
        snap.update({"remaining_tokens": -1, "used_pct": 0.0, "warning_level": "none"})
        return snap
    remaining = max(0, limit - used)
    pct = round(min(1.0, used / limit) if limit else 1.0, 4)
    snap.update({
        "remaining_tokens": remaining,
        "used_pct": pct,
        "credits_remaining": credits,
        "warning_level": _warning_level(pct, credits),
        "projected_exhaustion": _projected_exhaustion(org, limit, used, start, end),
        "daily_trend": _daily_trend(org),
        "weekly_trend": _weekly_trend(org),
    })
    if snap["warning_level"] == "blocked" and credits > 0:
        snap["warning_level"] = "orange"
        snap["note"] = "Over plan allowance — running on purchased credits."
    return snap


def _warning_level(pct: float, credits: int) -> str:
    if pct >= 1.0:
        return "blocked" if credits <= 0 else "orange"
    if pct >= 0.90:
        return "orange"
    if pct >= 0.75:
        return "yellow"
    return "none"


def _projected_exhaustion(org, limit: int, used: int, start, end):
    """Date the allowance runs out at the CURRENT burn rate (None when the
    month will comfortably cover usage)."""
    if limit <= 0 or used <= 0:
        return None
    days_elapsed = max(1, (utcnow() - start).days + 1)
    days_total = max(1, (end - start).days)
    daily_rate = used / days_elapsed
    if daily_rate <= 0:
        return None
    days_left_budget = max(0, (limit - used)) / daily_rate
    projected = utcnow() + timedelta(days=days_left_budget)
    if projected >= end:
        return None  # allowance outlasts the cycle
    return projected.isoformat()


def _daily_trend(org, days: int = 14) -> list[dict]:
    start = (utcnow() - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (AiUsageLog.objects.filter(org=org, created_at__gte=start)
            .annotate(day=TruncDate("created_at"))
            .values("day").annotate(tokens=Sum("total_tokens"), calls=models_calls_count())
            .order_by("day"))
    return [{"date": r["day"].isoformat(), "tokens": int(r["tokens"] or 0),
             "calls": int(r["calls"] or 0)} for r in rows]


def _weekly_trend(org, weeks: int = 8) -> list[dict]:
    start = (utcnow() - timedelta(weeks=weeks)).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = (AiUsageLog.objects.filter(org=org, created_at__gte=start)
            .annotate(day=TruncDate("created_at")).values("day")
            .annotate(tokens=Sum("total_tokens"), calls=models_calls_count()))
    # bucket into ISO weeks
    buckets: dict[str, dict] = {}
    for r in rows:
        iso = r["day"].isocalendar()
        key = f"{iso[0]}-W{iso[1]:02d}"
        b = buckets.setdefault(key, {"week": key, "tokens": 0, "calls": 0})
        b["tokens"] += int(r["tokens"] or 0)
        b["calls"] += int(r["calls"] or 0)
    return sorted(buckets.values(), key=lambda b: b["week"])


def models_calls_count():
    from django.db.models import Count

    return Count("id")
