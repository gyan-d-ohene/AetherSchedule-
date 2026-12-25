"""Profile optimization audits — the periodic half of the Self-Driving Profile.

kind=mobile audits the in-app BusinessProfile (tagline, about, photos, tags,
hours, pricing signals) against what converts in the feed. kind=linkedin
audits the connected LinkedIn profile (via core.linkedin). The fast model
scores 0-100, lists issues and concrete field-level rewrite suggestions;
applying a mobile audit writes the suggested fields back (whitelisted only).
"""
from __future__ import annotations

import logging

from aether_shared.utils import utcnow

from core import deepseek_client, linkedin

from apps.growth import gating

log = logging.getLogger("aether.growth.audits")

AUDIT_PROMPT = (
    "You are a profile-conversion auditor for a booking platform and LinkedIn. Audit the given "
    "business profile and return ONLY valid JSON: "
    '{"score":0-100,"summary":"2 sentences","strengths":["…"],'
    '"issues":[{"field":"…","severity":"high|medium|low","problem":"…"}],'
    '"recommendations":[{"field":"…","current":"…","suggested":"…","why":"…"}]}. '
    "Audit like a growth marketer: clarity of offer, trust signals (verification, reviews, hours, "
    "photos), searchability (keywords/tags), and booking friction. Score honestly — 40s are common."
)

# Fields the apply action may rewrite on the mobile profile (never contact data)
MOBILE_APPLY_FIELDS = ("tagline", "about", "tags")


def run_profile_audit(org, kind: str = "mobile") -> "object":  # -> ProfileAudit
    from apps.growth.models import ProfileAudit

    gating.require_audit_quota(org)
    settings = gating.settings_for_org(org)

    if kind == "linkedin":
        fields = linkedin.profile_fields()
        if not fields:
            raise ValueError("linkedin_not_connected")
        posts = linkedin.member_posts(count=10)
        fields["recent_posts"] = [p.get("commentary", "")[:200] for p in (posts[1] or [])][:10] \
            if posts[0] else []
        stat = {"follower_count": None, "post_count": None}
    else:
        from apps.mobile.models import BusinessProfile, VideoPost

        profile = BusinessProfile.objects.filter(org=org).first()
        if profile is None:
            raise ValueError("no_mobile_profile")
        fields = {
            "business_name": org.name,
            "category": profile.category, "price_range": profile.price_range,
            "tagline": profile.tagline, "about": profile.about,
            "website": profile.website, "phone": bool(profile.phone),
            "city": profile.city, "address": bool(profile.address_line),
            "opening_hours": profile.opening_hours, "tags": profile.tags,
            "cover_photo": bool(profile.cover_media),
            "is_verified": profile.is_verified,
            "rating": float(profile.rating_avg), "review_count": profile.rating_count,
        }
        stat = {
            "follower_count": profile.follower_count,
            "post_count": VideoPost.objects.filter(org=org, status="active").count(),
        }

    previous = ProfileAudit.objects.filter(org=org, kind=kind).order_by("-created_at").first()
    messages = [{"role": "system", "content": AUDIT_PROMPT},
                {"role": "user", "content": deepseek_client.prune_context(_payload(fields, stat), 1600)}]
    data = deepseek_client.chat_completion(messages, temperature=0.2, max_tokens=1200)
    parsed = deepseek_client.extract_json((data["choices"][0]["message"].get("content") or "")) or {}
    model = str(data.get("model") or deepseek_client.CHAT_MODEL_DEFAULT)

    audit = ProfileAudit(
        org=org, kind=kind,
        score=max(0, min(100, int(parsed.get("score") or 0))),
        previous_score=previous.score if previous else None,
        strengths=[str(s)[:300] for s in (parsed.get("strengths") or [])][:8],
        issues=[_clip_issue(i) for i in (parsed.get("issues") or [])][:8],
        recommendations=[_clip_rec(r) for r in (parsed.get("recommendations") or [])][:10],
        summary=str(parsed.get("summary") or "")[:1200],
        model=model,
    )
    audit.save()
    settings.last_audit_at = utcnow()
    settings.save(update_fields=["last_audit_at", "updated_at"])
    try:
        from apps.billing.usage import record_usage

        tokens = int((data.get("usage") or {}).get("total_tokens") or 0)
        record_usage(org=org, surface="summary", model=model,
                     prompt_tokens=tokens // 2, completion_tokens=tokens - tokens // 2)
    except Exception:  # noqa: BLE001
        log.exception("usage log failed for audit")
    return audit


def _payload(fields: dict, stat: dict) -> str:
    import json

    return json.dumps({"profile": fields, "stats": stat}, ensure_ascii=False, default=str)


def _clip_issue(i: dict) -> dict:
    if not isinstance(i, dict):
        return {"field": "general", "severity": "low", "problem": str(i)[:300]}
    return {"field": str(i.get("field") or "general")[:40],
            "severity": str(i.get("severity") or "low")[:10],
            "problem": str(i.get("problem") or "")[:500]}


def _clip_rec(r: dict) -> dict:
    if not isinstance(r, dict):
        return {"field": "general", "current": "", "suggested": str(r)[:500], "why": ""}
    return {"field": str(r.get("field") or "general")[:40],
            "current": str(r.get("current") or "")[:600],
            "suggested": str(r.get("suggested") or "")[:1200],
            "why": str(r.get("why") or "")[:600]}


def apply_audit(audit) -> dict:
    """Apply the audit's recommendations. Mobile: writes whitelisted fields.
    LinkedIn: returns the suggested text for manual/OAuth paste (no write
    scope for profile edits in the minimal scope set)."""
    from apps.growth.models import ProfileAudit

    if audit.kind == "mobile":
        from apps.mobile.models import BusinessProfile

        profile = BusinessProfile.objects.filter(org=audit.org).first()
        if profile is None:
            raise ValueError("no_mobile_profile")
        applied: list[str] = []
        for rec in audit.recommendations:
            field = str(rec.get("field") or "")
            if field in MOBILE_APPLY_FIELDS and rec.get("suggested"):
                if field == "tags":
                    tags = [str(t)[:24] for t in (rec["suggested"] if isinstance(rec["suggested"], list)
                                                  else str(rec["suggested"]).split(","))][:12]
                    setattr(profile, "tags", tags)
                else:
                    setattr(profile, field, str(rec["suggested"])[:140 if field == "tagline" else 3000])
                applied.append(field)
        profile.save(update_fields=[*MOBILE_APPLY_FIELDS, "updated_at"])
        audit.status = "applied"
        audit.applied_at = utcnow()
        audit.save(update_fields=["status", "applied_at", "updated_at"])
        return {"applied": applied, "kind": "mobile"}
    audit.status = "applied"
    audit.applied_at = utcnow()
    audit.save(update_fields=["status", "applied_at", "updated_at"])
    return {"applied": [], "kind": "linkedin",
            "suggestions": [r.get("suggested") for r in audit.recommendations if r.get("suggested")]}
