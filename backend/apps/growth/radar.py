"""Competitor Radar — cadence tracking + content-gap detection.

Observes each watchlist entry via OFFICIAL public data only:
  linkedin — core.linkedin.organization_posts (vanity name → org URN)
  mobile   — the competitor's public in-platform VideoPosts

Produces one RadarDigest per org per day: per-competitor cadence (posts/14d,
themes, top hours), theme gaps vs the org's own recent output ("nobody has
posted about X in 14 days — take it"), and a short AI narrative.
"""
from __future__ import annotations

import logging
import re
from collections import Counter
from datetime import timedelta

from django.utils import timezone

from aether_shared.utils import utcnow

from core import deepseek_client, linkedin

from apps.growth import gating
from apps.growth.models import CompetitorWatch, RadarDigest

log = logging.getLogger("aether.growth.radar")

STOPWORDS = set("""the a an and or of to in for with on your you our we their it is are be this that
how why what when best top new get make more most using tips guide free today now here
i my me at as by from will can do if not no out up about just so they them then than
""".split())

NARRATIVE_PROMPT = (
    "You are the growth strategist's radar assistant. Given competitor cadence JSON and the "
    "business's own themes, write 3-4 sentences: who is posting most, which theme is an open "
    "gap worth taking TODAY, and one concrete topic suggestion. Plain prose only."
)


def _themes_from_texts(texts: list[str], top: int = 5) -> list[str]:
    counter: Counter = Counter()
    for text in texts:
        words = re.findall(r"[a-z]{4,}", (text or "").lower())
        counter.update(w for w in words if w not in STOPWORDS)
    return [w for w, _ in counter.most_common(top)]


def _hours_from_posts(posts: list) -> list[int]:
    hours: list[int] = []
    for post in posts:
        ts = post.get("createdAt") or post.get("created_at") or ""
        try:
            # LinkedIn epoch ms or ISO
            if isinstance(ts, (int, float)):
                from datetime import datetime, timezone as tz

                hours.append(datetime.fromtimestamp(ts / 1000, tz.utc).hour)
            elif ts:
                hours.append(int(str(ts)[11:13]))
        except Exception:  # noqa: BLE001
            continue
    return hours


def _watch_linkedin(watch: CompetitorWatch) -> dict:
    ok, org_data, _ = linkedin.organization_by_vanity(watch.vanity_name)
    if not ok:
        return {"competitor": watch.name, "platform": "linkedin", "status": "unavailable"}
    urn = org_data.get("id") or org_data.get("urn") or ""
    urn = urn if str(urn).startswith("urn:") else f"urn:li:organization:{urn}"
    ok, posts, _ = linkedin.organization_posts(urn, count=20)
    if not ok:
        return {"competitor": watch.name, "platform": "linkedin", "status": "posts_unavailable"}
    texts = [str(p.get("commentary") or p.get("text") or "") for p in posts]
    since = utcnow() - timedelta(days=14)
    recent = len([p for p in posts if _posted_at(p) and _posted_at(p) >= since])
    return {
        "competitor": watch.name, "platform": "linkedin", "status": "ok",
        "posts_last_14d": recent,
        "themes": _themes_from_texts(texts),
        "top_times": sorted(set(_hours_from_posts(posts)))[:4],
    }


def _posted_at(post: dict):
    ts = post.get("createdAt") or post.get("created_at")
    try:
        if isinstance(ts, (int, float)):
            from datetime import datetime, timezone as tz

            return datetime.fromtimestamp(ts / 1000, tz.utc)
        if ts:
            from django.utils.dateparse import parse_datetime

            return parse_datetime(str(ts))
    except Exception:  # noqa: BLE001
        return None
    return None


def _watch_mobile(watch: CompetitorWatch) -> dict:
    from apps.mobile.models import VideoPost

    if not watch.mobile_org:
        return {"competitor": watch.name, "platform": "mobile", "status": "unavailable"}
    since = utcnow() - timedelta(days=14)
    posts = list(VideoPost.objects.filter(org=watch.mobile_org, status="active",
                                          created_at__gte=since)
                 .order_by("-created_at").values("caption", "created_at")[:40])
    return {
        "competitor": watch.name, "platform": "mobile", "status": "ok",
        "posts_last_14d": len(posts),
        "themes": _themes_from_texts([p["caption"] for p in posts]),
        "top_times": sorted({p["created_at"].hour for p in posts})[:4],
    }


def _own_themes(org) -> list[str]:
    from apps.mobile.models import VideoPost
    from apps.growth.models import DailyTopic

    texts = list(VideoPost.objects.filter(org=org, status="active")
                 .order_by("-created_at").values_list("caption", flat=True)[:20])
    texts += list(DailyTopic.objects.filter(org=org, status__in=("published", "approved"))
                  .order_by("-for_date").values_list("title", flat=True)[:20])
    return _themes_from_texts(texts, top=8)


def _detect_gaps(competitor_themes: list[str], own_themes: list[str],
                 competitor_counts: list[int]) -> list[dict]:
    """Themes the competitors own but the org hasn't touched recently."""
    own_set = set(own_themes)
    competitor_total = sum(competitor_counts) or 1
    gaps: dict[str, int] = {}
    for theme in competitor_themes:
        if theme in own_set:
            continue
        gaps[theme] = gaps.get(theme, 0) + 1
    ranked = sorted(gaps.items(), key=lambda kv: (-kv[1], kv[0]))
    out = []
    for theme, votes in ranked[:5]:
        out.append({
            "theme": theme,
            "competitors_on_it": votes,
            "days_since_seen": 14,  # not seen in the 14-day observation window
            "opportunity": (f"{votes}/{len(competitor_counts)} competitors are posting about "
                            f"'{theme}' and you are not — own this topic first."),
        })
    return out


def radar_digest(org, *, persist: bool = True) -> dict:
    """Build today's digest. Returns the payload dict; persists when asked."""
    watches = list(CompetitorWatch.objects.filter(org=org, active=True))
    cadence: list[dict] = []
    themes: list[str] = []
    counts: list[int] = []
    for watch in watches:
        try:
            entry = _watch_linkedin(watch) if watch.platform == "linkedin" else _watch_mobile(watch)
        except Exception as exc:  # noqa: BLE001
            log.warning("radar watch %s failed: %s", watch.id, exc)
            entry = {"competitor": watch.name, "platform": watch.platform, "status": "error"}
        cadence.append(entry)
        if entry.get("status") == "ok":
            themes.extend(entry.get("themes") or [])
            counts.append(entry.get("posts_last_14d") or 0)
    own = _own_themes(org)
    gaps = _detect_gaps(themes, own, counts) if themes else []
    narrative = ""
    model = ""
    if cadence:
        try:
            import json

            messages = [{"role": "system", "content": NARRATIVE_PROMPT},
                        {"role": "user", "content": deepseek_client.prune_context(json.dumps(
                            {"competitors": cadence, "own_themes": own, "gaps": gaps},
                            ensure_ascii=False, default=str), 700)}]
            model = deepseek_client.CHAT_MODEL_DEFAULT
            narrative = deepseek_client.chat_text(messages, max_tokens=220)
        except Exception:  # noqa: BLE001
            log.exception("radar narrative failed")
    payload = {"cadence": cadence, "gaps": gaps, "narrative": narrative}
    if persist and cadence:
        RadarDigest.objects.update_or_create(
            org=org, for_date=timezone.localdate(),
            defaults={"cadence": cadence, "gaps": gaps, "narrative": narrative, "model": model})
        settings = gating.settings_for_org(org)
        settings.last_radar_at = utcnow()
        settings.save(update_fields=["last_radar_at", "updated_at"])
    return payload
