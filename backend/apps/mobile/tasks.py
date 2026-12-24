"""Celery tasks for the mobile app."""
from __future__ import annotations

import logging

from celery import shared_task

log = logging.getLogger("aether.mobile")


@shared_task(name="mobile.purge_expired_stories")
def purge_expired_stories() -> dict:
    """Delete stories older than 24h (their expires_at has passed)."""
    from apps.mobile.services import purge_expired_stories as _purge

    result = _purge()
    log.info("story purge: %s", result)
    return result


@shared_task(name="mobile.feed_maintenance")
def feed_maintenance() -> dict:
    """Prune feed impressions older than 90 days to keep the analytics table
    small (impressions are only needed for ranking, which uses live counters)."""
    from datetime import timedelta

    from apps.mobile.models import FeedImpression

    from aether_shared.utils import utcnow

    cutoff = utcnow() - timedelta(days=90)
    deleted, _ = FeedImpression.objects.filter(created_at__lt=cutoff).delete()
    log.info("feed impressions pruned: %s", deleted)
    return {"deleted": deleted}
