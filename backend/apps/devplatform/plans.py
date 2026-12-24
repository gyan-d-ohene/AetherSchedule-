"""Developer API entitlement profile and legacy plan compatibility.

Historical organization and developer-key plan identifiers remain in the
schema for compatibility with existing records. Resolution is centralized in
this module so rate tiers, API capacity, and feature access use one policy
snapshot rather than duplicating plan logic across endpoints.
"""
from __future__ import annotations

PLAN_ORDER = ("standard",)
DEFAULT_RATE_TIERS: dict[str, int] = {"standard": 6000}

# Persisted organization/API-key rows may still contain historical plan slugs.
# Normalize them at the application boundary; do not rewrite existing records.
PLAN_ALIASES = {
    "standard": "standard",
    "free": "standard",
    "pro": "standard",
    "power": "standard",
    "business": "standard",
    "scale": "standard",
    "enterprise": "standard",
}

DEV_PLANS: dict[str, dict] = {
    "standard": {
        "name": "Standard",
        "rate_limit_per_minute": 6000,
        "burst_rate_per_10s": 2000,
        "max_keys": -1,
        "max_webhook_endpoints": -1,
        "webhook_events": "all",
        "mcp_connectors": -1,
        "graphql": True,
        "overage_mode": "soft_degrade",
        "overage_unit_price_micros": 0,  # retained for response-schema compatibility
        "included_calls_per_month": -1,
        "max_request_logs_days": 90,
        "batch_ops": 100,
        "ip_allowlists": True,
        "spend_caps": False,
        "sandbox_mode": True,
        "priority_support": True,
        "sla_uptime": True,
        "marketplace_publish": True,
        "revenue_share_pct": 0,  # compatibility field; marketplace settlement is separate
        "trial_days": 0,
        "scopes": "standard",
        "a2050_agents": True,
        "a2050_intents": True,
        "a2050_superpositions": True,
        "a2050_negotiations": True,
        "a2050_audit": True,
        "mtls": True,
        "multi_region_reads": True,
        "agent_priority_queue": True,
        "rate_tiers": {"standard": 6000, "high": 9000, "burst": 12000},
    },
}


def normalize_plan_slug(plan_slug: str | None) -> str:
    """Map current and historical identifiers to the published profile name."""
    return PLAN_ALIASES.get(str(plan_slug or "").strip().lower(), "standard")


def get_plan(plan_slug: str | None) -> dict:
    """Resolve historical identifiers to the current Standard profile."""
    return DEV_PLANS[normalize_plan_slug(plan_slug)]


def resolve_dev_plan_slug(org) -> str:
    """Return the canonical profile name for an organization."""
    return "standard"


def plan_limit(dev_slug: str, key: str):
    return DEV_PLANS[normalize_plan_slug(dev_slug)].get(key)


def plan_rate_tiers(dev_slug: str) -> dict[str, int]:
    """Return named request-rate tiers for the effective access profile."""
    return dict(DEV_PLANS[normalize_plan_slug(dev_slug)].get("rate_tiers") or DEFAULT_RATE_TIERS)


def rate_tier_allowed(dev_slug: str, tier: str) -> bool:
    if not tier:
        return False
    return str(tier) in plan_rate_tiers(dev_slug)


def rate_tier_limit(dev_slug: str, tier: str) -> int | None:
    return plan_rate_tiers(dev_slug).get(str(tier))


def upgrade_hint(dev_slug: str, feature: str) -> None:
    """Compatibility hook; the current resolver does not generate upgrade hints."""
    return None


# Webhook event groups: every org may subscribe to everything.
CORE_EVENT_PREFIXES = ("booking.", "waitlist.")
ALL_EVENT_PREFIXES = ("booking.", "waitlist.", "agent.", "app.", "handoff.")

API_CURRENT_VERSION = "2026-12-01"
API_MIN_SUPPORTED_VERSION = "2025-06-01"
API_DEPRECATION_WINDOW_DAYS = 180

