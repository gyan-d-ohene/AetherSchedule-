"""Predictive scheduling — learn WHEN this org's audience engages, then
schedule topics into the best slots.

Model v1: per (content_type, weekday, hour) engagement rate =
(likes + comments*2 + shares*3 + booking_clicks) / max(impressions,1),
computed from the org's own VideoPosts (views proxy impressions) and
FeedImpression rows; LinkedIn slots start from heuristic defaults until
LinkedIn engagement data accumulates. ``schedule_topics`` assigns each
approved topic the next best future slot.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db.models import Avg, F
from django.utils import timezone

from aether_shared.utils import utcnow

from apps.growth import gating
from apps.growth.models import DailyTopic, PredictiveSlot

log = logging.getLogger("aether.growth.predictive")

MODEL_VERSION = "v1"

# LinkedIn heuristic priors (UTC) until real data exists — weekday mornings
# and lunch tend to outperform; refined later from member post engagement.
LINKEDIN_PRIOR_SLOTS = [(0, 7), (1, 7), (2, 7), (3, 7), (4, 7), (1, 12), (2, 12), (3, 12)]


def rebuild_slots(org, content_type: str = "video") -> int:
    """Recompute the org's (weekday, hour) engagement table. Returns rows written."""
    from apps.mobile.models import VideoPost

    posts = list(VideoPost.objects.filter(org=org, status="active")
                 .order_by("-created_at").values(
                     "created_at", "views", "like_count", "comment_count",
                     "share_count", "booking_clicks")[:300])
    buckets: dict[tuple, dict] = {}
    for p in posts:
        key = (p["created_at"].weekday(), p["created_at"].hour)
        b = buckets.setdefault(key, {"eng": 0, "views": 0, "n": 0})
        b["eng"] += p["like_count"] + p["comment_count"] * 2 + p["share_count"] * 3 + p["booking_clicks"]
        b["views"] += max(p["views"], 1)
        b["n"] += 1
    written = 0
    for (dow, hour), b in buckets.items():
        score = round(b["eng"] / b["views"], 6)
        PredictiveSlot.objects.update_or_create(
            org=org, content_type=content_type, day_of_week=dow, hour=hour,
            defaults={"score": score, "sample": b["views"], "model_version": MODEL_VERSION})
        written += 1
    if content_type == "video":
        _ensure_linkedin_priors(org)
    return written


def _ensure_linkedin_priors(org) -> None:
    for dow, hour in LINKEDIN_PRIOR_SLOTS:
        PredictiveSlot.objects.get_or_create(
            org=org, content_type="linkedin", day_of_week=dow, hour=hour,
            defaults={"score": 1.0 - 0.05 * hour % 1, "sample": 0,
                      "model_version": "prior"})


def best_times(org, content_type: str = "video", limit: int = 7) -> list[dict]:
    """Top slots (highest score first), for the UI's best-time display."""
    qs = PredictiveSlot.objects.filter(org=org, content_type=content_type).order_by("-score")
    return [{"day_of_week": s.day_of_week, "hour": s.hour,
             "score": round(s.score, 5), "sample": s.sample,
             "model_version": s.model_version} for s in qs[:limit]]


def schedule_topics(org) -> int:
    """Assign each approved topic (mobile+linkedin) the next best slot.
    Only runs when predictive_scheduling is on the org's tier AND enabled."""
    if not (gating.feature(org, "predictive_scheduling") and
            gating.settings_for_org(org).predictive_enabled):
        return 0
    now = utcnow()
    topics = list(DailyTopic.objects.filter(
        org=org, status__in=("approved", "scheduled"),
        scheduled_at__isnull=True) | DailyTopic.objects.filter(
            org=org, status="scheduled", scheduled_at__lt=now))
    count = 0
    for topic in topics:
        ctype = "linkedin" if topic.platform in ("linkedin", "both") else "video"
        slot = _next_best_slot(org, ctype, now)
        if slot is None:
            continue
        scheduled = slot
        topic.scheduled_at = scheduled
        topic.status = "scheduled"
        topic.save(update_fields=["scheduled_at", "status", "updated_at"])
        count += 1
    return count


def _next_best_slot(org, content_type: str, after):
    """The soonest (datetime > after) matching a learned/prior slot."""
    slots = list(PredictiveSlot.objects.filter(org=org, content_type=content_type)
                 .order_by("-score")[:6])
    if not slots:
        return None
    candidates = []
    for day_offset in range(0, 7):
        day = (after + timedelta(days=day_offset))
        for s in slots:
            candidate = day.replace(hour=int(s.hour), minute=0, second=0, microsecond=0)
            if candidate > after:
                # rank by score first, then soonness (score * decay)
                decay = 1.0 - 0.05 * day_offset
                candidates.append((s.score * decay, candidate))
    if not candidates:
        return None
    candidates.sort(key=lambda c: (-c[0], c[1]))
    return candidates[0][1]
