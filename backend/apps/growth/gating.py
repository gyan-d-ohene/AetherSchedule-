"""Growth Engine — tier entitlement enforcement.

Every growth surface funnels through ``require()`` which converts the tier
matrix (apps.billing.tiers) into hard gates with 402 + upgrade-path payloads.
Monthly quotas (audits, handoffs) count real usage in the current window.
"""
from __future__ import annotations

from django.http import JsonResponse

from aether_shared.utils import utcnow

from core.api import ApiError

from apps.billing import tiers as tier_matrix
from apps.billing.usage import get_or_create_subscription

UPGRADE_URL = "/pricing"  # web pricing route; mobile deep-links to the paywall


def active_tier(org) -> str:
    """The org's current tier: 'free' unless a Paystack subscription is active."""
    if org is None:
        return "free"
    sub = getattr(org, "subscription", None)  # OneToOne reverse, may be unsaved
    if sub is None:
        sub = get_or_create_subscription(org)
    if sub.status == "active" and sub.tier:
        return sub.tier
    return "free"


def feature(org, name: str):
    return tier_matrix.feature_value(active_tier(org), name)


def require(org, name: str, needed: bool | int = True):
    """Raise UpgradeRequired (→ 402) when the org's tier does not satisfy
    `name`. `needed` is a bool for feature flags, an int for quantities
    (pass the requested quantity, e.g. radar watchlist size 3)."""
    tier = active_tier(org)
    tier_matrix.require_feature(tier, name, needed)


def upgrade_payload(exc: "tier_matrix.UpgradeRequired") -> dict:
    return {
        "error": {
            "code": "upgrade_required",
            "feature": exc.feature,
            "min_tier": exc.min_tier or "enterprise",
            "upgrade_url": UPGRADE_URL,
            "message": (
                f"'{exc.feature.replace('_', ' ')}' is not part of your current plan. "
                f"Upgrade to {exc.min_tier or 'enterprise'} to unlock it."
            ),
        }
    }


def upgrade_response(exc: "tier_matrix.UpgradeRequired") -> JsonResponse:
    return JsonResponse(upgrade_payload(exc), status=402)


def quota_used_audits_month(org) -> int:
    from apps.growth.models import ProfileAudit

    start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return ProfileAudit.objects.filter(org=org, created_at__gte=start).count()


def quota_audits_left(org) -> int:
    limit = feature(org, "profile_audits_per_month") or 0
    if limit == -1:
        return -1
    return max(0, limit - quota_used_audits_month(org))


def require_audit_quota(org) -> None:
    left = quota_audits_left(org)
    if left == 0:
        raise ApiError(402, "upgrade_required",
                       "Monthly profile-audit quota reached. Upgrade your plan or wait for the next cycle.",
                       details={"feature": "profile_audits_per_month", "upgrade_url": UPGRADE_URL})


def require_radar_slot(org) -> None:
    """Watchlist capacity: the request is 'current count + 1'."""
    from apps.growth.models import CompetitorWatch

    limit = feature(org, "competitor_radar_rivals") or 0
    if limit == -1:
        return
    if limit == 0:
        tier_matrix.require_feature(active_tier(org), "competitor_radar_rivals", 1)
        return
    if CompetitorWatch.objects.filter(org=org, active=True).count() >= limit:
        raise ApiError(402, "upgrade_required",
                       "Competitor Radar watchlist is full on your plan. Upgrade to watch more rivals.",
                       details={"feature": "competitor_radar_rivals", "upgrade_url": UPGRADE_URL})


def settings_for_org(org):
    from apps.growth.models import GrowthSettings

    return GrowthSettings.objects.get_or_create(org=org)[0]
