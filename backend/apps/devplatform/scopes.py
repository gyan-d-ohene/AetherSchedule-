"""API scope registry and validation policy.

Scopes are explicit resource/action grants. The wildcard scope is reserved for
trusted internal credentials and is never accepted through customer-managed
API-key or OAuth scope registration.
"""
from __future__ import annotations

STANDARD_SCOPES: tuple[str, ...] = (
    "read:event_types", "write:event_types",
    "read:availability", "write:availability",
    "read:bookings", "write:bookings",
    "read:waitlist", "write:waitlist",
    "read:holds", "write:holds",
    "read:scheduling_links", "write:scheduling_links",
    "read:calendars", "read:workflows", "write:workflows",
    "read:routing_forms", "write:routing_forms",
    "read:payments", "write:payments",
    "read:webhooks", "write:webhooks",
    "read:usage",
    "mcp:book",        # MCP/AI connector booking actions
    "mcp:read",        # MCP/AI connector read actions
    # --- v3.3 Aether 2050 (AI-proof layer) ---
    "read:agents", "write:agents",
    "read:intents", "write:intents",
    "read:superpositions", "write:superpositions",
    "read:negotiations", "write:negotiations",
    "read:wallet", "write:wallet",
    "read:standing_orders", "write:standing_orders",
    "write:freeze",
    "read:lotteries", "write:lotteries",
    "read:attention", "write:attention",
    "read:access_policies", "write:access_policies",
)

EXTENDED_SCOPES: tuple[str, ...] = (
    "read:analytics",
    "read:audit",
    "read:marketplace",
    "write:marketplace",
    "read:customers",      # CRM-lite export (PII — extended family)
    "write:customers",
    "read:billing",
    "write:billing",
    "graphql:query",
    "batch:execute",
    "agent:notify",        # agent webhooks + proactive notifications
)

ALL_SCOPES = STANDARD_SCOPES + EXTENDED_SCOPES
SUPER_SCOPES = ("*",)

# Scope families are retained for compatibility with older callers. The
# current Standard profile exposes the complete customer-manageable registry.
CUSTOMER_SCOPES = STANDARD_SCOPES + EXTENDED_SCOPES
SCOPE_FAMILIES = {
    "standard": CUSTOMER_SCOPES,
    "extended": CUSTOMER_SCOPES,
}


def validate_scopes(requested, plan_family: str = "standard") -> tuple[list[str], list[str]]:
    """Return (accepted, rejected) for externally registered credentials.

    The wildcard grant is intentionally excluded. Publishable-key callers
    supply their fixed read-only scopes before invoking this validator.
    """
    family = set(SCOPE_FAMILIES.get(plan_family, CUSTOMER_SCOPES))
    if not isinstance(requested, list):
        return [], []
    accepted, rejected = [], []
    for scope in requested:
        s = str(scope).strip()
        if not s:
            continue
        (accepted if s in family else rejected).append(s)
    return accepted, rejected


def scope_allows(granted: list[str], required: str) -> bool:
    """mcp:read implies read:*; write implies read of the same resource."""
    if "*" in granted:
        return True
    if required in granted:
        return True
    if required.startswith("read:"):
        resource = required.split(":", 1)[1]
        if f"write:{resource}" in granted:
            return True
        if "mcp:read" in granted:
            return True
    if required.startswith("mcp:book"):
        return "mcp:book" in granted
    if required.startswith("write:"):
        resource = required.split(":", 1)[1]
        if required in ("write:bookings", "write:event_types") and "mcp:book" in granted:
            return True
    return False
