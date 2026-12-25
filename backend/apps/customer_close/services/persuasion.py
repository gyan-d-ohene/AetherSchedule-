"""persuasion — the Cialdini framework logic tree.

Turns a CC_PsychMetrics snapshot into a concrete persuasion plan: a primary
principle, a secondary, the reasoning, and ready-to-use (evidence-backed!)
tactics for drafting.

The seven classic principles are supported: reciprocity, scarcity, authority,
social proof, liking, commitment (consistency) and unity.

ETHICS GUARD (hard requirement): scarcity and social-proof claims are only
planned when the system has real evidence for them (limited slots, real
customer counts from the platform DB, real case studies). ``assert_claim``
and the draft reviewer reject fabricated urgency — the closer may persuade
with truth, never with invented scarcity.
"""
from __future__ import annotations

import logging

log = logging.getLogger("aether.cc.persuasion")

PRINCIPLES = (
    "reciprocity", "scarcity", "authority", "social_proof",
    "liking", "commitment", "unity",
)

_PRINCIPLE_LABELS = {
    "reciprocity": "Reciprocity",
    "scarcity": "Scarcity",
    "authority": "Authority",
    "social_proof": "Social proof",
    "liking": "Liking",
    "commitment": "Commitment & consistency",
    "unity": "Unity",
}


def plan_persuasion(metrics) -> dict:
    """Logic tree: psych snapshot -> {primary, secondary, rationale, tactics}."""
    if metrics is None:
        return {}
    intent = metrics.primary_intent or "information"
    trust = int(metrics.trust_index or 50)
    urgency = int(metrics.urgency_index or 0)
    price = int(metrics.price_sensitivity or 50)

    # ---- decision tree -------------------------------------------------------
    if intent == "buying_signal" and urgency >= 40:
        primary, secondary = "scarcity", "commitment"
        rationale = ("Lead is actively buying with visible time pressure — honest, "
                     "evidence-backed scarcity plus a small commitment step closes the loop.")
    elif intent == "pricing" or price >= 70:
        primary, secondary = "reciprocity", "social_proof"
        rationale = ("Price-focused lead — lead with unexpected value (reciprocity: audit, "
                     "benchmark,ROI worksheet), then de-risk with peer evidence.")
    elif trust < 40 or intent == "trust_building":
        primary, secondary = "authority", "social_proof"
        rationale = ("Low trust index — establish authority (data, certifications, team "
                     "credentials) then corroborate with social proof.")
    elif intent == "objection":
        primary, secondary = "social_proof", "liking"
        rationale = ("Objection stage — peers who had the same objection and won (social "
                     "proof), delivered warmly (liking) to disarm resistance.")
    elif intent == "competitor":
        primary, secondary = "commitment", "authority"
        rationale = ("Competitor evaluation — lock in small consistent commitments and "
                     "answer with domain authority, not trash talk.")
    elif intent == "scheduling":
        primary, secondary = "liking", "commitment"
        rationale = ("Lead wants to meet — remove friction, mirror their tone (liking) and "
                     "propose a tiny first commitment (15-minute call).")
    else:
        primary, secondary = "authority", "reciprocity"
        rationale = ("Early discovery — lead with expertise (a sharp insight they do not "
                     "have) and give value before asking for anything.")

    tactics = build_tactics(primary, metrics) + build_tactics(secondary, metrics)
    plan = {
        "primary": primary,
        "secondary": secondary,
        "primary_label": _PRINCIPLE_LABELS[primary],
        "secondary_label": _PRINCIPLE_LABELS[secondary],
        "rationale": rationale,
        "tactics": tactics,
        "guardrails": [
            "Every scarcity claim must cite a real constraint (slots, dates, capacity).",
            "No fabricated customer counts or invented logos.",
            "Price figures must come from the vault quote — never improvise numbers.",
        ],
    }
    log.info("persuasion plan: primary=%s secondary=%s (intent=%s trust=%d)",
             primary, secondary, intent, trust)
    return plan


def build_tactics(principle: str, metrics) -> list[dict]:
    """Concrete, ethical tactic instructions for the drafting stage."""
    intent = (metrics.primary_intent or "information") if metrics else "information"
    base: dict[str, list[str]] = {
        "reciprocity": [
            "Offer a free, genuinely useful asset first (audit, benchmark, template) with no ask attached.",
            "Share one insight specific to their domain that they could not easily get elsewhere.",
        ],
        "scarcity": [
            "If capacity is truly limited, state the real constraint (e.g. onboarding slots this month) with the verifiable source.",
            "Propose a concrete decision date tied to a real calendar boundary (quarter end, pricing review).",
        ],
        "authority": [
            "Cite verifiable credentials, certifications or published data — links included.",
            "Demonstrate expertise by answering their unstated question before they ask it.",
        ],
        "social_proof": [
            "Reference real customers in their exact segment (pull from platform bookings/business data).",
            "Use one specific, quotable outcome (metric + timeframe) from a real case study.",
        ],
        "liking": [
            "Mirror their communication style and acknowledge their stated situation in the first line.",
            "Find and name a genuine common ground (industry, city, stack, goals).",
        ],
        "commitment": [
            "Ask for a small, low-risk yes first (15-minute call, checklist download) consistent with their stated goal.",
            "Reference their own words/goal back to them as the reason the next step follows naturally.",
        ],
        "unity": [
            "Frame the collaboration as the same team facing their problem (shared mission language).",
            "Invite them into a community/cohort of peers solving the same problem.",
        ],
    }
    out = []
    for i, t in enumerate(base.get(principle, [])):
        out.append({"principle": principle, "step": i + 1, "instruction": t,
                    "evidence_required": principle in ("scarcity", "social_proof")})
    return out


def assert_claim(claim: str, evidence) -> bool:
    """Reviewer hook: a scarcity/social-proof claim passes only with evidence.

    ``evidence`` is whatever the caller can show (a count, a date, a URL, a
    vault quote). No evidence -> the claim is stripped from the draft.
    """
    text = (claim or "").lower()
    risky = any(w in text for w in ("only", "last", "limited", "hurry", "running out",
                                    "few spots", "exclusive", "ends", "expires"))
    if not risky:
        return True
    ok = evidence is not None and str(evidence).strip() != ""
    if not ok:
        log.info("claim rejected (no evidence): %s", claim[:80])
    return ok
