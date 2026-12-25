"""Marketplace Celery tasks — escrow release sweep (30-day hold)."""
from __future__ import annotations

import logging

from config.celery import app

log = logging.getLogger("aether.marketplace.tasks")


@app.task(name="marketplace.release_escrow")
def release_escrow() -> dict:
    from apps.marketplace.services import release_escrow_batch

    result = release_escrow_batch()
    if result.get("released") or result.get("failed"):
        log.info("escrow sweep: %s", result)
    return result
