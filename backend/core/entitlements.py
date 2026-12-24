"""Organization entitlement resolution and compatibility enforcement.

The module exposes the historical resolver and enforcement function names
used throughout the application. Current limits and feature flags are
centralized here; usage snapshots are still calculated for operational
reporting. Persisted plan identifiers remain for compatibility with existing
organization records.
"""
from __future__ import annotations

from aether_shared.utils import utcnow

# Canonical profile name exposed by the current entitlement resolver.
PLAN_ORDER = ("standard",)

# Default entitlement profile used by the current resolver.
UNLIMITED_PLAN_LIMITS: dict = {
    "max_event_types": -1,
    "max_members": -1,
    "max_seats": -1,
    "max_teams": -1,
    "max_resources": -1,
    "max_bookings_per_month": -1,
    "calendar_connections_limit": -1,
    "round_robin": True,
    "collective_events": True,
    "resource_scheduling": True,
    "routing_forms": True,
    "managed_templates": True,
    "waitlist": True,
    "solver_recommendations": True,
    "focus_time_clustering": True,
    "payments_enabled": False,  # payment processing is disabled in the default profile
    "video_integrations": True,
    "crm_integrations": True,
    "whatsapp_booking": True,
    "webhooks": True,
    "api_access": True,
    "custom_domain": True,
    "white_label": True,
    "sso_saml": True,
    "audit_logs": True,
    "data_retention_api": True,
    "sms_reminders_quota": -1,
    "aether_x_tier": "org",
    "aether_x_monthly_messages": -1,
    "aether_x_autonomous": True,
    "sso": True,
    "ai_scheduling": True,
    "priority_support": True,
}

# Historical import alias retained for compatibility with existing callers.
FREE_PLAN_LIMITS = UNLIMITED_PLAN_LIMITS

# Persisted slugs are resolved to the same current profile; these keys remain
# here until legacy organization records can be migrated safely.
PLAN_DEFAULT_LIMITS: dict[str, dict] = {
    slug: UNLIMITED_PLAN_LIMITS for slug in ("free", "pro", "business", "enterprise")
}

COUNT_FIELDS = (
    "max_event_types", "max_members", "max_seats", "max_teams", "max_resources",
    "max_bookings_per_month", "calendar_connections_limit", "sms_reminders_quota",
    "aether_x_monthly_messages",
)

FEATURE_FIELDS = (
    "round_robin", "collective_events", "resource_scheduling", "routing_forms",
    "managed_templates", "waitlist", "solver_recommendations", "focus_time_clustering",
    "video_integrations", "crm_integrations", "whatsapp_booking",
    "webhooks", "api_access", "custom_domain", "white_label", "sso_saml",
    "audit_logs", "data_retention_api", "aether_x_autonomous",
    "sso", "ai_scheduling", "priority_support",
)


def plan_for_org(org):
    """Legacy hook — there is no PricingPlan book anymore. Returns None."""
    return None


def limits_for_org(org) -> dict:
    """Return the default feature and capacity profile for an organization."""
    return dict(UNLIMITED_PLAN_LIMITS)


def org_usage(org) -> dict:
    """Current consumed counts (reported for dashboards, never enforced)."""
    from apps.orgs.models import Membership, Team
    from apps.scheduling.models import Booking, EventType, Resource

    from apps.platform.models import ConnectedAccount

    month_start = utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return {
        "event_types": EventType.objects.filter(org=org, deleted_at__isnull=True).count(),
        "members": Membership.objects.filter(org=org, status="active").count(),
        "seats": Membership.objects.filter(org=org, status="active").count(),
        "teams": Team.objects.filter(org=org, deleted_at__isnull=True).count(),
        "resources": Resource.objects.filter(org=org, deleted_at__isnull=True).count(),
        "bookings_this_month": Booking.objects.filter(org=org, starts_at__gte=month_start).count(),
        "calendar_connections": ConnectedAccount.objects.filter(
            org=org, revoked_at__isnull=True).count(),
    }


def org_entitlements(org) -> dict:
    """Full entitlement snapshot (used by the console + the AI tools)."""
    limits = limits_for_org(org)
    usage = org_usage(org)
    out = {"plan": "standard", "plan_name": "Standard", "usage": usage, "limits": {}}
    usage_key_map = {
        "max_event_types": "event_types",
        "max_members": "members",
        "max_seats": "seats",
        "max_teams": "teams",
        "max_resources": "resources",
        "max_bookings_per_month": "bookings_this_month",
        "calendar_connections_limit": "calendar_connections",
    }
    for key in COUNT_FIELDS:
        used = 0 if key in ("aether_x_monthly_messages", "sms_reminders_quota") \
            else usage.get(usage_key_map.get(key, ""), 0)
        out["limits"][key] = {
            "limit": -1,
            "used": used,
            "remaining": None,  # unlimited
        }
    out["features"] = {k: True for k in FEATURE_FIELDS}
    out["aether_x_tier"] = "org"
    return out


def required_plan_for(entitlement: str) -> str | None:
    """Compatibility hook; the current resolver does not emit plan requirements."""
    return None


def require_entitlement(org, entitlement: str, label: str | None = None) -> None:
    """Compatibility hook; the current resolver does not reject this entitlement."""
    return None


def enforce_limit(org, key: str, current_count: int, label: str) -> None:
    """Compatibility hook; count enforcement is not applied by this resolver."""
    return None


def enforce_feature(org, feature: str, label: str) -> None:
    """Compatibility hook; feature gating is not applied by this resolver."""
    return None
