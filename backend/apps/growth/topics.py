"""Self-Driving Profile — AI daily topic generation + publishing.

Flow: every org with topics enabled gets N tier-gated topics per day. The
generator grounds the prompt in the org's live data (business profile,
recent posts, AiKnowledge chunks, competitor radar gaps from yesterday's
digest) and asks the fast DeepSeek model for a JSON topic pack. Publishing
supports LinkedIn directly (via core.linkedin, the house/business account)
and mobile (the drafted caption is attached to the business's next video
post through topic_id).
"""
from __future__ import annotations

import json as _json
import logging

from django.utils import timezone

from aether_shared.utils import utcnow

from core import deepseek_client
from core.api import ApiError

from apps.growth import gating
from apps.growth.models import DailyTopic, RadarDigest

log = logging.getLogger("aether.growth.topics")

SYSTEM_PROMPT = (
    "You are the growth strategist for a local-services business. Produce a DAILY topic pack "
    "for their social content. Topics must be specific to THIS business (category, city, "
    "services, audience), commercially useful (drive bookings and followers), non-generic, and "
    "each must include a scroll-stopping hook and a ready-to-publish caption (60-140 words, "
    "conversational, one call-to-action to book through the app). Return ONLY valid JSON: "
    '{"topics":[{"title":"…","angle":"…","hook":"…","body":"caption text","hashtags":["#…"],'
    '"platform":"mobile|linkedin|both","rationale":"why this topic today"}]}. No markdown.'
)


def _org_context(org) -> dict:
    from apps.mobile.models import BusinessProfile, VideoPost

    profile = BusinessProfile.objects.filter(org=org).first()
    recent = list(VideoPost.objects.filter(org=org, status="active")
                  .order_by("-created_at").values_list("caption", flat=True)[:10])
    return {
        "business_name": org.name,
        "category": getattr(profile, "category", ""),
        "city": getattr(profile, "city", ""),
        "tagline": getattr(profile, "tagline", ""),
        "about": (getattr(profile, "about", "") or "")[:600],
        "tags": getattr(profile, "tags", []) or [],
        "recent_post_themes": recent,
    }


def _knowledge_chunks(org) -> list[str]:
    from apps.aetherai.models import AiKnowledge

    qs = AiKnowledge.objects.filter(scope="org", ref_id=str(org.id))
    if not qs.exists():
        qs = AiKnowledge.objects.filter(scope="platform")
    return [f"{k.title}: {k.content}" for k in qs.order_by("-version")[:4]]


def _radar_gaps(org) -> list[dict]:
    latest = RadarDigest.objects.filter(org=org).order_by("-for_date").first()
    return (latest.gaps or []) if latest else []


def topics_cap(org) -> int:
    val = gating.feature(org, "topics_per_day") or 0
    return val


def generate_daily_topics(org, *, force: bool = False) -> list[DailyTopic]:
    """Generate today's topic pack (idempotent — re-running refreshes drafts)."""
    cap = topics_cap(org)
    if cap == 0:
        from apps.billing.tiers import UpgradeRequired

        raise UpgradeRequired("topics_per_day", None)
    settings = gating.settings_for_org(org)
    today = timezone.localdate()
    existing = DailyTopic.objects.filter(org=org, for_date=today)
    if existing.exists() and not force:
        return list(existing.order_by("slot"))
    existing.filter(status="drafted").delete()  # regenerate only drafts

    context = _org_context(org)
    chunks = _knowledge_chunks(org)
    gaps = _radar_gaps(org)
    user_prompt = (
        _json.dumps({"business": context, "knowledge": chunks[:4], "competitor_gaps": gaps[:5],
                     "count": cap, "date": today.isoformat()}, ensure_ascii=False)
        + "\nProduce exactly {n} topics as JSON.".replace("{n}", str(cap))
    )
    messages = deepseek_client.build_grounded_messages(
        SYSTEM_PROMPT, chunks, user_message=user_prompt[:8000])
    data = deepseek_client.chat_completion(messages, temperature=0.7, max_tokens=2200)
    text = (data["choices"][0]["message"].get("content") or "").strip()
    parsed = deepseek_client.extract_json(text) or {}
    items = parsed.get("topics") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list) or not items:
        raise ApiError(502, "ai_bad_payload",
                       "The AI returned an unusable topic pack. Try again shortly.")
    tokens = int((data.get("usage") or {}).get("total_tokens") or 0)
    model = str(data.get("model") or deepseek_client.CHAT_MODEL_DEFAULT)

    out: list[DailyTopic] = []
    for idx, item in enumerate(items[:cap], start=1):
        if not isinstance(item, dict) or not item.get("title"):
            continue
        topic = DailyTopic(
            org=org, for_date=today, slot=idx,
            title=str(item.get("title"))[:200],
            angle=str(item.get("angle") or "")[:300],
            hook=str(item.get("hook") or "")[:300],
            body_draft=str(item.get("body") or "")[:4000],
            hashtags=[str(h)[:40] for h in (item.get("hashtags") or [])][:8],
            platform=str(item.get("platform") or "mobile")[:12],
            source="radar" if gaps and idx == 1 else "ai",
            rationale=str(item.get("rationale") or "")[:1000],
            model=model,
        )
        topic.save()
        out.append(topic)
    settings.last_topic_date = today
    settings.save(update_fields=["last_topic_date", "updated_at"])
    # token accounting — the growth generator draws from the org's AI allowance
    try:
        from apps.billing.usage import record_usage

        record_usage(org=org, surface="summary", model=model,
                     prompt_tokens=max(0, tokens // 2), completion_tokens=max(0, tokens - tokens // 2))
    except Exception:  # noqa: BLE001
        log.exception("usage log failed for topics")
    if not out:
        raise ApiError(502, "ai_bad_payload", "The AI produced no usable topics. Try again.")
    return out


def publish_to_linkedin(org, topic: DailyTopic, *, include_link: bool = True) -> dict:
    """Publish one topic's caption to LinkedIn as the business/house account.
    Optionally wraps the org website into an OutcomeLink for attribution."""
    from core import linkedin

    if not linkedin.is_configured():
        raise ApiError(503, "linkedin_not_configured",
                       "LinkedIn is not connected yet. Connect it from the admin panel "
                       "(Configuration → LinkedIn) to publish topics.")
    text = topic.body_draft or topic.hook or topic.title
    if topic.hashtags:
        text += "\n\n" + " ".join(topic.hashtags[:5])
    link_url = ""
    if include_link:
        profile_url = _org_site(org)
        if profile_url:
            from apps.growth.outcome import ensure_link, link_public_url

            link = ensure_link(org, profile_url, label=f"topic:{topic.title[:60]}",
                               topic=topic)
            link_url = link_public_url(link)
            text += f"\n\nBook us here: {link_url}"
    result = linkedin.create_post(text, as_org=True, link_url=link_url)
    if result.get("ok"):
        topic.status = "published"
        topic.published_at = utcnow()
        topic.linkedin_urn = result.get("urn") or ""
        topic.save(update_fields=["status", "published_at", "linkedin_urn", "updated_at"])
    else:
        raise ApiError(502, "linkedin_publish_failed",
                       f"LinkedIn rejected the post: {result.get('error') or 'unknown error'}")
    return {"ok": True, "urn": topic.linkedin_urn, "outcome_link": link_url or None}


def _org_site(org) -> str:
    from apps.mobile.models import BusinessProfile

    profile = BusinessProfile.objects.filter(org=org).first()
    url = getattr(profile, "website", "") or ""
    return url.strip()


def attach_topic_to_post(org, topic_id: str, post) -> bool:
    """Wire a mobile video post back to its topic (publishes the topic)."""
    topic = DailyTopic.objects.filter(id=topic_id, org=org).first()
    if not topic:
        return False
    topic.post = post
    topic.status = "published"
    topic.published_at = utcnow()
    topic.save(update_fields=["post", "status", "published_at", "updated_at"])
    return True
