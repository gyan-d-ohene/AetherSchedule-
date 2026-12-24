"""Periodic maintenance tasks for accounts and scheduling."""
from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger("aether.tasks")


@shared_task(name="accounts.cleanup_expired_sessions")
def cleanup_expired_sessions() -> int:
    from django.db.models import Q
    from django.utils import timezone

    from apps.accounts.models import UserSession, AuthToken

    now = timezone.now()
    n1 = UserSession.objects.filter(Q(expires_at__lt=now) & Q(revoked_at__isnull=False)).delete()[0]
    n2 = UserSession.objects.filter(expires_at__lt=now - timezone.timedelta(days=30)).delete()[0]
    n3 = AuthToken.objects.filter(expires_at__lt=now - timezone.timedelta(days=7)).delete()[0]
    logger.info("cleaned sessions/tokens: %s", n1 + n2 + n3)
    return n1 + n2 + n3


@shared_task(name="scheduling.hold_expiry_sweep")
def hold_expiry_sweep() -> int:
    from apps.scheduling.services import hold_expiry_sweep

    return hold_expiry_sweep()


@shared_task(name="scheduling.booking_reminders")
def booking_reminders() -> int:
    from apps.scheduling.services import booking_reminders

    return booking_reminders()


@shared_task(name="scheduling.waitlist_sweep")
def waitlist_sweep() -> int:
    from apps.scheduling.services import waitlist_sweep

    return waitlist_sweep()


@shared_task(name="scheduling.series_expand")
def series_expand() -> int:
    from apps.scheduling.services import series_expand

    return series_expand()
