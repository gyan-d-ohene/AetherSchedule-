"""Index the whole platform into AI knowledge.

Usage:
    python manage.py ai_sync_knowledge          # platform facts + live DB entities
    python manage.py ai_sync_knowledge --live   # only the live DB entities
"""
from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.aetherai import knowledge as kb


class Command(BaseCommand):
    help = "Index platform capabilities and every live business/service into AI knowledge."

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="Only re-index live DB entities")
        parser.add_argument("--quiet", action="store_true")

    def handle(self, *args, **options):
        if options["live"]:
            outcome = {"live": kb.sync_live_data(), "platform": 0}
        else:
            outcome = kb.sync_all()
        msg = f"AI knowledge indexed: {outcome.get('platform', 0)} platform + {outcome.get('live', 0)} live rows."
        if not options["quiet"]:
            self.stdout.write(self.style.SUCCESS(msg))
