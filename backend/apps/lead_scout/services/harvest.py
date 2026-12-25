"""Harvest + qualification — turn discovery candidates into CC_Lead rows.

``upsert_candidate`` dedupes on domain (fallback: email / profile URL) so the
same company discovered by three different OSS tools is ONE lead with three
scout touches, not three junk rows. ``qualify`` scores ICP fit, intent and
reachability into a single 0-100 score with human-readable reasons — the
number that decides whether the deal is handed to the closer.
"""
from __future__ import annotations

import logging

from aether_shared.utils import utcnow

from apps.customer_close.models import CC_Lead
from apps.lead_scout.models import ScoutRun

log = logging.getLogger("aether.scout")

# Simple, explainable scoring weights (sum <= 100).
WEIGHTS = {
    "domain": 20,          # has a real web domain (discoverable company)
    "email": 15,           # reachable contact
    "snippet": 15,         # external tool returned meaningful context
    "icp": 30,             # matches the source's ICP keywords
    "signal": 20,          # inbound buying signal already seen
}


def upsert_candidate(candidate: dict, run: ScoutRun | None = None) -> tuple[CC_Lead, bool]:
    """Create or enrich one CC_Lead from a discovery candidate.

    Returns (lead, created). Scout provenance is accumulated on the lead
    (``source_detail``) so operators can audit which tool found what.
    """
    company = (candidate.get("company") or candidate.get("name") or "").strip()[:200]
    domain = (candidate.get("domain") or "").strip().lower()[:200]
    email = (candidate.get("email") or "").strip().lower()[:200]
    url = (candidate.get("profile_url") or "").strip()[:500]

    lead = None
    if domain:
        lead = CC_Lead.objects.filter(domain=domain).first()
    if lead is None and email:
        lead = CC_Lead.objects.filter(contact_email=email).first()
    if lead is None and url and not domain:
        lead = CC_Lead.objects.filter(profile_url=url).first()
    if lead is None and company and not domain:
        lead = CC_Lead.objects.filter(company__iexact=company).first()

    adapter = (candidate.get("adapter") or "manual")[:60]
    touch = f"{adapter}:{utcnow().strftime('%Y-%m-%d')}"
    created = lead is None
    if created:
        lead = CC_Lead.objects.create(
            company=company or domain or "Unknown company",
            domain=domain,
            contact_name=(candidate.get("name") or "")[:120] if adapter == "social" else "",
            contact_email=email,
            profile_url=url,
            source="scout",
            research_notes=(candidate.get("snippet") or "")[:4000],
            score_reasons={"touches": [touch], "snippets": [(candidate.get("snippet") or "")[:300]]},
        )
    else:
        reasons = lead.score_reasons or {}
        touches = list(reasons.get("touches") or [])
        if touch not in touches:
            touches.append(touch)
        snippets = list(reasons.get("snippets") or [])
        if candidate.get("snippet") and len(snippets) < 5:
            snippets.append((candidate.get("snippet") or "")[:300])
        lead.score_reasons = {**reasons, "touches": touches[-10:], "snippets": snippets[-5:]}
        if domain and not lead.domain:
            lead.domain = domain
        if email and not lead.contact_email:
            lead.contact_email = email
        if url and not lead.profile_url:
            lead.profile_url = url
        if candidate.get("snippet"):
            lead.research_notes = ((lead.research_notes + "\n---\n" + candidate["snippet"])[:8000])
        lead.save(update_fields=["score_reasons", "domain", "contact_email", "profile_url",
                                 "research_notes", "updated_at"])
    if run:
        run.leads_created += 1 if created else 0
        run.leads_updated += 0 if created else 1
    return lead, created


def qualify(lead: CC_Lead, icp_keywords: list[str] | None = None) -> tuple[int, list[str]]:
    """Score a lead 0-100 (ICP fit + intent + reachability). Deterministic and
    explainable — every point is justified in the returned reasons list."""
    reasons: list[str] = []
    score = 0
    haystack = " ".join(filter(None, [
        lead.company, lead.domain, lead.profile_url, lead.research_notes[:2000],
        lead.psych_state.get("last_inbound", "") if isinstance(lead.psych_state, dict) else "",
    ])).lower()

    if lead.domain:
        score += WEIGHTS["domain"]
        reasons.append("has web domain")
    if lead.contact_email:
        score += WEIGHTS["email"]
        reasons.append("contact email found")
    if lead.research_notes.strip():
        score += WEIGHTS["snippet"]
        reasons.append("research context captured")
    if icp_keywords:
        hits = [kw for kw in icp_keywords if str(kw).lower() in haystack]
        if hits:
            score += min(WEIGHTS["icp"], 10 * len(hits))
            reasons.append(f"ICP keywords: {', '.join(hits[:5])}")
    else:
        score += WEIGHTS["icp"] // 2
        reasons.append("no ICP list configured (neutral fit)")
    if lead.scout_signals.exclude(status="discarded").exists():
        score += WEIGHTS["signal"]
        reasons.append("inbound buying signal")
    if lead.intent_score:
        bonus = max(0, min(WEIGHTS["signal"], lead.intent_score // 5))
        score += bonus
        if bonus:
            reasons.append(f"intent score {lead.intent_score}")

    score = max(0, min(100, score))
    lead.score = score
    lead.score_reasons = {**(lead.score_reasons or {}), "qualify": {
        "score": score, "reasons": reasons, "at": utcnow().isoformat()}}
    if score >= 70:
        lead.stage = "qualified" if lead.stage in ("new", "researched") else lead.stage
    elif score < 25 and lead.stage == "new":
        lead.stage = "disqualified"
    lead.save(update_fields=["score", "score_reasons", "stage", "updated_at"])
    log.info("qualified lead %s -> %d (%s)", lead.id, score, "; ".join(reasons))
    return score, reasons
