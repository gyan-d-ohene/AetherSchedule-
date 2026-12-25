"""Seed the marketplace flywheel with FIRST-PARTY connectors (Directive 3:
the platform itself proves the model and earns from day one).

  python manage.py seed_first_party_connectors

Creates/updates the platform seller and three first-party listings with an
active v1.0.0 version each, published status. Idempotent.
"""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand

from apps.marketplace.models import ConnectorListing, ConnectorVersion, SellerProfile

FIRST_PARTY = [
    {
        "name": "LinkedIn Automation (Official)",
        "slug": "linkedin-automation-official",
        "category": "automation",
        "tagline": "Research prospects, draft + schedule LinkedIn topics, track outcomes.",
        "description": (
            "The platform's own LinkedIn connector. Adds linkedin.research, "
            "linkedin.post and linkedin.audit tools to the Growth Engine and the "
            "Customer Close agent. Uses the Bootstrap-Store OAuth tokens; every "
            "call is logged and rate-limited. First-party — 0% seller commission "
            "on installs, 5% still flows to the marketplace ledger for accounting."),
        "price_cents": 0,
        "manifest": {
            "entrypoint": "aether.first_party.linkedin",
            "scopes": ["linkedin:read", "linkedin:post"],
            "resources": {"cpu": 0.25, "memory_mb": 256},
            "first_party": True,
        },
    },
    {
        "name": "Cold Outreach Kit (Official)",
        "slug": "cold-outreach-kit-official",
        "category": "crm",
        "tagline": "Objection-aware outreach sequences wired into the CC agent vault.",
        "description": (
            "First-party outreach connector: sequences, follow-up cadences and "
            "objection counters generated from CcVault, delivered through the "
            "unified NotificationService (email/WhatsApp/SMS). Never contacts a "
            "prospect without an operator-approved run."),
        "price_cents": 1900,
        "manifest": {
            "entrypoint": "aether.first_party.outreach",
            "scopes": ["notifications:send", "cc:vault:read"],
            "resources": {"cpu": 0.25, "memory_mb": 256},
            "first_party": True,
        },
    },
    {
        "name": "Topic Research Pro (Official)",
        "slug": "topic-research-pro-official",
        "category": "analytics",
        "tagline": "Daily topic packs + competitor gap detection for any niche.",
        "description": (
            "First-party research connector exposing the Growth Engine's topic "
            "generator and Competitor Radar to other platform businesses as a "
            "marketplace product. Powers 'post what works, not what's trendy'."),
        "price_cents": 900,
        "manifest": {
            "entrypoint": "aether.first_party.topics",
            "scopes": ["growth:topics", "growth:radar"],
            "resources": {"cpu": 0.5, "memory_mb": 512},
            "first_party": True,
        },
    },
]


class Command(BaseCommand):
    help = "Seed first-party marketplace connectors (idempotent)."

    def handle(self, *args, **options):
        seller = SellerProfile.objects.filter(domain="aetherschedule.internal").first()
        if seller is None:
            # First-party seller has no human user; create the platform user lazily.
            from django.contrib.auth import get_user_model

            User = get_user_model()
            user = User.objects.filter(email="platform@aetherschedule.internal").first()
            if user is None:
                user = User(email="platform@aetherschedule.internal",
                            username="aether-platform", is_staff=True, is_active=True)
                user.set_unusable_password()
                user.save()
            seller = SellerProfile.objects.create(
                user=user, display_name="AetherSchedule (First Party)",
                domain="aetherschedule.internal", domain_verification="verified")
        created = 0
        for spec in FIRST_PARTY:
            listing, was_created = ConnectorListing.objects.get_or_create(
                slug=spec["slug"],
                defaults={
                    "seller": seller, "name": spec["name"], "category": spec["category"],
                    "tagline": spec["tagline"], "description": spec["description"],
                    "status": "published", "price_cents": spec["price_cents"],
                })
            if was_created:
                created += 1
                ConnectorVersion.objects.create(
                    listing=listing, version="1.0.0",
                    changelog="First release — platform-maintained.",
                    manifest=json.loads(json.dumps(spec["manifest"])), is_active=True)
            else:
                listing.status = "published"
                listing.save(update_fields=["status", "updated_at"])
        self.stdout.write(self.style.SUCCESS(
            f"first-party connectors seeded ({created} created, "
            f"{len(FIRST_PARTY) - created} updated)"))
