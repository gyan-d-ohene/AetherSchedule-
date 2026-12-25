"""Knowledge engine — the AI knows everything about the app because the app's
data IS the AI's knowledge base.

Two layers:
  1. Platform truth (static): what the product can do, how booking works,
     deep links, invite codes, feed rules, developer platform surface.
  2. Live database index (dynamic): every business (organization + mobile
     BusinessProfile), every public event type, pricing plans, staff guides —
     re-indexed from the DB on demand (TTL-guarded) so answers never go stale.

Retrieval: keyword pre-filter -> local embedding cosine ranking. Org-scoped
rows are only retrievable by users who own / follow that business, so the
assistant never leaks one business's data to another user.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.db.models import Q

from core.deepseek_client import cosine, embed, hash_fallback_vector

from apps.aetherai.models import AiKnowledge

log = logging.getLogger("aether.ai.knowledge")

# --------------------------------------------------------------------------------------
# static platform truth (indexed by ai_sync_knowledge)
# --------------------------------------------------------------------------------------

PLATFORM_FACTS = [
    {
        "title": "AetherSchedule platform overview",
        "keywords": "what is aetherschedule platform overview product scheduling booking",
        "content": (
            "AetherSchedule is an enterprise scheduling and booking platform. Users book real-world "
            "appointments with businesses directly from the mobile app or the web — no visit to a "
            "website is required. Businesses (organizations) publish their profiles, services and "
            "opening hours; users search, follow, chat with and book them. The same account works on "
            "web and app simultaneously."
        ),
        "source": "doc:platform",
    },
    {
        "title": "Booking flow on the app",
        "keywords": "book appointment how booking flow slots confirm cancel reschedule",
        "content": (
            "Booking flow: pick a business -> choose a service (event type) -> pick an open slot -> "
            "confirm. Bookings can be cancelled or rescheduled from the Bookings tab. The assistant "
            "can do all of it in chat: search businesses, show open slots and book or cancel on "
            "request. Statuses include pending, confirmed, cancelled and completed."
        ),
        "source": "doc:booking",
    },
    {
        "title": "Business codes and deep links",
        "keywords": "code invite link deep link paste redeem b/ booking page share",
        "content": (
            "Every business has shareable booking codes and links. Pasting a code in the app's "
            "Redeem screen (or opening a shared link like https://<host>/b/<code>) takes the user "
            "straight to that business's booking page in the app — universal links on iOS, app "
            "links on Android, with an in-app handoff page on the web."
        ),
        "source": "doc:deeplinks",
    },
    {
        "title": "Feed and stories rules",
        "keywords": "feed videos stories tiktok like comment follow post who can post",
        "content": (
            "The feed is a TikTok-style vertical video feed of businesses. ONLY registered "
            "businesses (organizations), enterprises, people and developers with accounts can post "
            "videos or stories — regular customers cannot publish. Users can like, comment, share, "
            "follow and tap a post to book that business instantly. Stories expire after 24 hours."
        ),
        "source": "doc:feed",
    },
    {
        "title": "Messaging businesses in the app",
        "keywords": "chat message business communicate conversation inbox",
        "content": (
            "Users can message any business in the app (Conversations tab). Messages are real-time "
            "scoped to the user-business pair; businesses answer from their console. The AI "
            "assistant is a separate conversation with Aether itself."
        ),
        "source": "doc:chat",
    },
    {
        "title": "AI assistant capabilities (Aether)",
        "keywords": "ai assistant aether memory remember delete history capabilities what can you do",
        "content": (
            "Aether is the platform's own AI, powered by local open-weight models on the operator's "
            "hardware — no external AI provider sees any data. It remembers durable facts about the "
            "user across conversations (deep memory), knows the whole platform from the live "
            "database, can search businesses, show availability and book or cancel appointments "
            "with tools. Users can view what Aether remembers, delete individual memories, forget "
            "everything, and delete their chat history at any time."
        ),
        "source": "doc:ai",
    },
    {
        "title": "Privacy and data control",
        "keywords": "privacy delete data erase history memory gdpr account control",
        "content": (
            "Users own their data: chat history is deletable per conversation or entirely; AI "
            "memories are listable, individually deletable and erasable in one tap. Deleting chat "
            "history removes messages and conversation summaries; long-term memories are managed "
            "separately in the Memory panel. All AI inference happens locally — conversations are "
            "never sent to any external AI provider."
        ),
        "source": "doc:privacy",
    },
    {
        "title": "Business console on the app",
        "keywords": "business console dashboard post story appointment manage codes analytics",
        "content": (
            "Business members get an in-app console: publish videos and stories, manage appointment "
            "requests (accept/decline), view analytics, create booking codes, edit their profile and "
            "opening details. New businesses registered on the website automatically get an app "
            "profile — searchable by every user."
        ),
        "source": "doc:console",
    },
    {
        "title": "Developer platform",
        "keywords": "developer api keys sdk webhooks oauth mcp integrate docs",
        "content": (
            "Developers integrate via the developer platform: API keys with scoped permissions and "
            "usage quotas, OAuth2 apps, webhooks (v2), Python/TypeScript/Dart SDKs, an MCP server "
            "and sandbox data. Everything is manageable from the Developers section of the web app."
        ),
        "source": "doc:developers",
    },
]


def knowledge_stale(max_age_hours: int | None = None) -> bool:
    from datetime import timedelta

    from aether_shared.utils import utcnow

    hours = max_age_hours or int(getattr(settings, "AETHER_AI_KNOWLEDGE_TTL_HOURS", 24))
    newest = AiKnowledge.objects.order_by("-updated_at").first()
    return newest is None or (utcnow() - newest.updated_at) > timedelta(hours=hours)


def sync_platform_truth() -> int:
    """(Re)index the static platform facts. Returns number of rows written."""
    written = 0
    for fact in PLATFORM_FACTS:
        _upsert("platform", "", "", fact["title"], fact["content"], fact["keywords"], fact["source"])
        written += 1
    return written


def sync_live_data() -> int:
    """(Re)index every business + event type from the live DB."""
    written = 0
    from apps.mobile.models import BusinessProfile
    from apps.orgs.models import Organization
    from apps.scheduling.models import EventType

    profiles = {p.org_id: p for p in BusinessProfile.objects.select_related("org")}
    for org in Organization.objects.filter(status="active").iterator():
        p = profiles.get(org.id)
        name = org.name
        parts = [f"{name} is a business on AetherSchedule (slug: {org.slug})."]
        if p:
            cat = p.get_category_display() if callable(getattr(p, "get_category_display", None)) else p.category
            parts.append(
                f"Category: {cat}. Price range: {p.get_price_range_display() if p.price_range else 'n/a'}. "
                f"City/area: {p.city or 'n/a'}, {p.country or ''}. Rating: {p.rating_avg or 'n/a'} "
                f"({p.rating_count} reviews). Tagline: {(p.tagline or '')[:140]}. About: {(p.about or '')[:300]}"
            )
        else:
            parts.append(f"Plan: {org.plan}. Description: {(org.description or '')[:300]}")
        _upsert("org", str(org.id), org.slug, f"Business: {name}", " ".join(parts),
                f"{name} {org.slug} business profile", "db:orgs", ref_title_prefix="")
        written += 1

    for et in EventType.objects.filter(status="active", visibility="public",
                                       deleted_at__isnull=True).select_related("org").iterator():
        _upsert("event_type", str(et.id), et.slug,
                f"Service: {et.name} ({et.org.name})",
                f"{et.name} is a {et.duration_minutes}-minute service offered by {et.org.name} "
                f"(slug: {et.org.slug}). ${(et.price_cents or 0) / 100:.2f}. "
                f"Description: {(et.description or '')[:300]}",
                f"{et.name} {et.org.name} service", "db:event_types")
        written += 1
    return written


def sync_all() -> dict:
    a = sync_platform_truth()
    b = sync_live_data()
    log.info("aether_ai knowledge sync: %d platform + %d live rows", a, b)
    return {"platform": a, "live": b, "total": a + b}


def _upsert(scope: str, ref_id: str, ref_slug: str, title: str, content: str,
            keywords: str, source: str, ref_title_prefix: str = "") -> AiKnowledge:
    row = AiKnowledge.objects.filter(scope=scope, ref_id=ref_id, title=title).first()
    try:
        vec = embed([f"{title}. {content}"[:900]])[0]
    except Exception:  # noqa: BLE001 — embed model offline: keyword-searchable stub
        vec = hash_fallback_vector(f"{title} {keywords} {content}"[:900])
    if row is None:
        row = AiKnowledge(scope=scope, ref_id=ref_id, ref_slug=ref_slug, title=title,
                          content=content, keywords=keywords[:400], embedding=vec,
                          source=source)
    else:
        row.content = content
        row.keywords = keywords[:400]
        row.embedding = vec
        row.version += 1
        row.source = source
    row.save()
    return row


# --------------------------------------------------------------------------------------
# retrieval
# --------------------------------------------------------------------------------------

def retrieve(query: str, *, user=None, limit: int | None = None) -> list[AiKnowledge]:
    """Best knowledge chunks for a query, visibility-scoped to the viewer."""
    max_rows = limit or int(getattr(settings, "AETHER_AI_MAX_KNOWLEDGE", 6))
    qs = AiKnowledge.objects.all()
    if user is not None:
        from apps.mobile.models import Follow

        followed_orgs = list(Follow.objects.filter(user=user).values_list("org_id", flat=True))
        owned_orgs = list(_user_org_ids(user))
        qs = qs.filter(Q(scope="platform") | Q(scope="developer") | Q(scope="guide")
                       | Q(scope="booking_policy")
                       | Q(ref_id__in=[str(o) for o in owned_orgs + followed_orgs]))
    tokens = [t for t in query.lower().split() if len(t) > 2][:12]
    candidates = list(qs.only("id", "scope", "ref_slug", "title", "content",
                              "keywords", "embedding")[:1200])
    if tokens:
        kw = AiKnowledge.objects.filter(
            Q(keywords__icontains=tokens[0]) | Q(title__icontains=tokens[0]) |
            Q(content__icontains=tokens[0]))
        for t in tokens[1:6]:
            kw = kw | AiKnowledge.objects.filter(
                Q(keywords__icontains=t) | Q(title__icontains=t) | Q(content__icontains=t))
        kw_ids = {str(k.id) for k in kw.only("id")[:400]}
        candidates = [c for c in candidates if str(c.id) in kw_ids] or candidates
    try:
        qvec = embed([query])[0]
    except Exception:  # noqa: BLE001
        qvec = hash_fallback_vector(query)

    def _score(k: AiKnowledge) -> float:
        s = cosine(qvec, k.embedding or [])
        low_q = query.lower()
        for t in tokens:
            if t in k.title.lower():
                s += 0.08
        if k.ref_slug and k.ref_slug in low_q:
            s += 0.2
        return s

    return sorted(candidates, key=_score, reverse=True)[:max_rows]


def as_context(chunks: list[AiKnowledge]) -> str:
    if not chunks:
        return ""
    return "\n".join(f"- [{k.scope}] {k.title}: {k.content[:600]}" for k in chunks)


def _user_org_ids(user) -> list:
    from apps.orgs.models import Organization

    return list(Organization.objects.filter(
        Q(owner=user) | Q(memberships__user=user, memberships__status="active"),
    ).values_list("id", flat=True)[:50])
