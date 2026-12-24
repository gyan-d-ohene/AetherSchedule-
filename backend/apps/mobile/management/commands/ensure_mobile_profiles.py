"""Backfill mobile-app state for existing organizations (V5 migration helper).

Creates the mobile BusinessProfile for every organization and optionally mints
a default booking code per org. Idempotent — safe to run repeatedly.

Usage:
    python manage.py ensure_mobile_profiles            # profiles only
    python manage.py ensure_mobile_profiles --codes    # + a default code per org
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Ensure every organization has a mobile BusinessProfile (and optional booking code)."

    def add_arguments(self, parser):
        parser.add_argument("--codes", action="store_true",
                            help="Also mint a default booking code for orgs that have none.")

    def handle(self, *args, **opts):
        from apps.mobile.services import create_booking_code, ensure_business_profile
        from apps.orgs.models import Organization

        new_profiles = 0
        new_codes = 0
        from apps.mobile.models import BusinessProfile

        for org in Organization.objects.filter(status="active").iterator():
            _profile, created = BusinessProfile.objects.get_or_create(org=org)
            new_profiles += int(created)
            if opts["codes"] and not org.booking_codes.exists():
                create_booking_code(org, label="Default booking code", created_by=org.owner)
                new_codes += 1
        self.stdout.write(self.style.SUCCESS(
            f"BusinessProfiles ensured ({new_profiles} new); booking codes minted: {new_codes}"))
