"""Tier catalog — the single source of truth for subscription pricing AND
the complete entitlement matrix ("what you actually get").

Deployment defaults come from settings.SUBSCRIPTION_TIERS so operators can
adjust without code changes; every accessor funnels through this module.

Structure of one tier entry:
    {
      "label", "price_usd_month", "ai_tokens_month", "ai_enabled",
      "features": { …the matrix below… }
    }

Feature matrix keys (the pricing page renders exactly this, grouped):
    ai/automation   topics_per_day, profile_audits_per_month,
                    competitor_radar_rivals, predictive_scheduling
    attribution     outcome_attribution (0 none / 1 basic clicks+leads /
                    2 full +revenue), human_handoffs_per_month
    business        content_channels, ad_posts, external_links, seats
    platform        marketplace_seller, dev_api, white_label, sso
    support         support_level, priority_support, sla

Semantic conventions: -1 = unlimited, 0 = disabled. feature LEVELS are ints.
"""
from __future__ import annotations

from django.conf import settings

TIER_ORDER = ("free", "growth", "dominance", "enterprise")

# Feature matrix keys in display order, with human labels + group. The
# pricing page and /api/v1/billing/plans render exactly this contract.
FEATURE_MATRIX: dict[str, dict] = {
    "topics_per_day":            {"label": "AI daily topics (Self-Driving Profile)", "group": "AI automation", "fmt": "count"},
    "profile_audits_per_month":  {"label": "Profile optimization audits / month",        "group": "AI automation", "fmt": "count"},
    "competitor_radar_rivals":   {"label": "Competitor Radar watchlist",                 "group": "AI automation", "fmt": "count"},
    "predictive_scheduling":     {"label": "Predictive best-time scheduling",            "group": "AI automation", "fmt": "bool"},
    "outcome_attribution":       {"label": "Outcome attribution (post → $)",             "group": "Attribution",   "fmt": "level"},
    "human_handoffs_per_month":  {"label": "AI → human handoffs / month",                "group": "Attribution",   "fmt": "count"},
    "content_channels":          {"label": "Publishing channels",                        "group": "Business",      "fmt": "count"},
    "ad_posts":                  {"label": "Ad Posts with CTA + pricing",                "group": "Business",      "fmt": "bool"},
    "external_links":            {"label": "External links on posts",                    "group": "Business",      "fmt": "bool"},
    "seats":                     {"label": "Team seats",                                 "group": "Business",      "fmt": "count"},
    "marketplace_seller":        {"label": "Marketplace connector seller",               "group": "Platform",      "fmt": "bool"},
    "dev_api":                   {"label": "Developer API + API keys",                   "group": "Platform",      "fmt": "bool"},
    "white_label":               {"label": "White-label / custom domain",                "group": "Platform",      "fmt": "bool"},
    "sso":                       {"label": "SSO / SAML",                                 "group": "Platform",      "fmt": "bool"},
    "priority_support":          {"label": "Priority support",                           "group": "Support",       "fmt": "bool"},
    "sla":                       {"label": "Uptime SLA + dedicated manager",             "group": "Support",       "fmt": "bool"},
}

OUTCOME_LEVEL_LABELS = ("None", "Clicks + leads", "Clicks + leads + revenue")
SUPPORT_LEVEL_LABELS = ("Community", "Email", "Priority", "Dedicated")


def tier_catalog() -> dict:
    """{tier_key: {label, price_usd_month, ai_tokens_month, ai_enabled, features}}."""
    return dict(settings.SUBSCRIPTION_TIERS)


def tier_for(key: str) -> dict | None:
    return tier_catalog().get(key)


def tier_tokens(key: str) -> int:
    """Monthly AI token allowance; -1 = unlimited, 0 = AI disabled."""
    cfg = tier_for(key) or {}
    return int(cfg.get("ai_tokens_month", 0))


def tier_ai_enabled(key: str) -> bool:
    return bool((tier_for(key) or {}).get("ai_enabled", False))


def features_for(key: str) -> dict:
    """The full entitlement matrix for one tier (defaults filled in)."""
    cfg = tier_for(key) or {}
    feats = cfg.get("features") or {}
    out: dict = {}
    for fk in FEATURE_MATRIX:
        out[fk] = feats.get(fk, _default_feature(fk))
    return out


def _default_feature(fk: str):
    defaults = {
        "topics_per_day": 0, "profile_audits_per_month": 0, "competitor_radar_rivals": 0,
        "predictive_scheduling": False, "outcome_attribution": 0, "human_handoffs_per_month": 0,
        "content_channels": 1, "ad_posts": False, "external_links": False, "seats": 1,
        "marketplace_seller": False, "dev_api": False, "white_label": False, "sso": False,
        "priority_support": False, "sla": False,
    }
    return defaults.get(fk, 0)


def feature_value(key: str, feature: str):
    """Raw entitlement value; returns None when the tier/feature is unknown."""
    if feature not in FEATURE_MATRIX:
        return None
    return features_for(key).get(feature)


def min_tier_for(feature: str, needed: bool | int = True) -> str | None:
    """Cheapest tier whose matrix satisfies the requirement (for 402 payloads)."""
    for key in TIER_ORDER:
        val = feature_value(key, feature)
        if val is None:
            continue
        if isinstance(needed, bool) or isinstance(val, bool):
            if bool(val) == bool(needed):
                return key
        else:  # numeric entitlement: needed is the minimum quantity (-1 wins)
            if val == -1 or val >= needed:
                return key
    return None


def require_feature(key: str, feature: str, needed: bool | int = True) -> None:
    """Raise UpgradeRequired when `key`'s tier does not satisfy `feature`."""
    val = feature_value(key, feature)
    if val is None:
        raise UpgradeRequired(feature, None)
    satisfied = (bool(val) == bool(needed)) if isinstance(needed, bool) or isinstance(val, bool) \
        else (val == -1 or val >= needed)
    if not satisfied:
        raise UpgradeRequired(feature, min_tier_for(feature, needed))


class UpgradeRequired(Exception):
    """Raised by entitlement checks; callers convert to ApiError(402)."""

    def __init__(self, feature: str, min_tier: str | None):
        super().__init__(f"upgrade_required:{feature}")
        self.feature = feature
        self.min_tier = min_tier


def public_catalog() -> list[dict]:
    """Pricing-page payload (ordered Free → Enterprise). Includes the decoy
    structure: Growth is positioned as the default choice, Dominance is the
    anchored premium, Enterprise carries unlimited AI + custom everything."""
    catalog = tier_catalog()
    highlights = {
        "free": ["Bookings + team pages", "Mobile 'Me' side", "Community support", "No AI"],
        "growth": ["Everything in Free", "Platform AI assistant — 10k tokens/mo",
                   "Self-Driving Profile: 3 AI topics/day", "1 profile audit/mo + Competitor Radar (1 rival)",
                   "Outcome attribution: clicks + leads", "Ad Posts + external links", "50 AI→human handoffs/mo"],
        "dominance": ["Everything in Growth", "Advanced AI — 100k tokens/mo",
                      "10 AI topics/day + weekly audits", "Competitor Radar ×5 + predictive scheduling",
                      "Full revenue attribution (post → $)", "Unlimited handoffs + priority support",
                      "Developer API + marketplace seller"],
        "enterprise": ["Everything in Dominance", "Unlimited AI tokens",
                       "Unlimited topics, audits, radar, seats", "White-label + SSO + custom domain",
                       "Uptime SLA + dedicated manager", "Custom onboarding + volume pricing"],
    }
    out: list[dict] = []
    for key in TIER_ORDER:
        if key not in catalog:
            continue
        cfg = catalog[key]
        out.append({
            "tier": key,
            "label": cfg["label"],
            "price_usd_month": cfg["price_usd_month"],
            "ai_tokens_month": cfg["ai_tokens_month"],
            "ai_enabled": cfg.get("ai_enabled", False),
            "highlights": highlights.get(key, []),
            "popular": key == "growth",
            "flagship": key == "dominance",
        })
    return out


def feature_matrix_payload() -> list[dict]:
    """The grouped comparison matrix for the pricing page:
    [{group, rows:[{feature,label,values:{tier:display}}]}]."""
    catalog = tier_catalog()
    groups: dict[str, list] = {}
    for fk, meta in FEATURE_MATRIX.items():
        values: dict[str, str] = {}
        for tk in TIER_ORDER:
            raw = feature_value(tk, fk)
            values[tk] = _display_value(meta["fmt"], raw, fk)
        groups.setdefault(meta["group"], []).append({"feature": fk, "label": meta["label"], "values": values})
    return [{"group": g, "rows": rows} for g, rows in groups.items()]


def _display_value(fmt: str, raw, feature: str) -> str:
    if raw in (None, 0) and fmt in ("count", "level"):
        return "—" if fmt == "count" else "None"
    if fmt == "bool":
        return "Yes" if raw else "—"
    if fmt == "level":
        if feature == "outcome_attribution":
            return OUTCOME_LEVEL_LABELS[int(raw)] if int(raw) < len(OUTCOME_LEVEL_LABELS) else str(raw)
        return str(raw)
    # count
    if raw == -1:
        return "Unlimited"
    return str(raw)
