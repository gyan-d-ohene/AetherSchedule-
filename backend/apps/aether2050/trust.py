"""Trust scoring (feature 152/153/175).

Trust is computed from the immutable AgentTrustEvent ledger, never edited by
hand. Rescore walks the ledger, sums weights, clamps to 0-1000 and maps to a
tier. Anomaly-driven demotions: an `anomaly` or `no_show` event in the last
24h drops the autonomy level by one step (never below L0) — agents earn
autonomy slowly and lose it instantly.
"""
from __future__ import annotations

from apps.aether2050.models import (
    AUTONOMY_LEVELS,
    TRUST_EVENT_WEIGHTS,
    TRUST_TIER_THRESHOLDS,
    AgentIdentity,
    AgentTrustEvent,
)

SCORE_MIN, SCORE_MAX = 0, 1000
DEMOTE_EVENT_KINDS = ("anomaly", "no_show", "dispute_lost", "policy_violation")


def tier_for_score(score: int) -> str:
    tier = "unrated"
    for name, threshold in sorted(TRUST_TIER_THRESHOLDS.items(), key=lambda kv: kv[1]):
        if score >= threshold:
            tier = name
    return tier


def record_trust_event(identity: AgentIdentity, kind: str, detail: dict | None = None) -> AgentTrustEvent:
    weight = TRUST_EVENT_WEIGHTS.get(kind, 0)
    return AgentTrustEvent.objects.create(
        identity=identity, kind=kind, weight=weight, detail=detail or {},
    )


def rescore_identity(identity: AgentIdentity) -> dict:
    """Recompute score/tier from the full ledger; demote autonomy on recent
    severe events. Returns the delta for event emission."""
    from aether_shared.utils import utcnow

    events = list(identity.trust_events.all())
    score = 500 + sum(e.weight for e in events)
    score = max(SCORE_MIN, min(SCORE_MAX, score))
    tier = tier_for_score(score)

    prev_score, prev_tier, prev_level = identity.trust_score, identity.trust_tier, identity.autonomy_level
    identity.trust_score = score
    identity.trust_tier = tier

    new_level = prev_level
    cutoff = utcnow().timestamp() - 24 * 3600
    recent_bad = [e for e in events if e.kind in DEMOTE_EVENT_KINDS and e.scored_at.timestamp() >= cutoff]
    if recent_bad:
        idx = AUTONOMY_LEVELS.index(prev_level) if prev_level in AUTONOMY_LEVELS else 0
        new_level = AUTONOMY_LEVELS[max(0, idx - 1)]
        identity.autonomy_level = new_level
    identity.save(update_fields=["trust_score", "trust_tier", "autonomy_level"])
    return {
        "did": identity.did,
        "previous_score": prev_score, "score": score,
        "previous_tier": prev_tier, "tier": tier,
        "previous_autonomy": prev_level, "autonomy": new_level,
        "demoted": new_level != prev_level,
    }


def rescore_org(org) -> int:
    n = 0
    for identity in AgentIdentity.objects.filter(org=org, status__in=("self_attested", "verified")):
        rescore_identity(identity)
        n += 1
    return n


def autonomy_allows(identity: AgentIdentity, needed: str) -> bool:
    """L-needed or higher required; L0 agents may only observe."""
    order = {a: i for i, a in enumerate(AUTONOMY_LEVELS)}
    return order.get(identity.autonomy_level, 0) >= order.get(needed, 0)
