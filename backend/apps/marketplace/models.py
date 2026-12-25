"""Connector Marketplace — data models (Directive 3).

Developers build, host and monetise their OWN connectors as sandboxed Docker
containers running on our server. The platform takes 5% of every sale via
Paystack Transfers with a 30-day escrow hold. Google-auth-verified sellers
only; every listing passes automated + DeepSeek-assisted security scanning
before publication.

  SellerProfile     Google-auth developer identity + domain verification
  ConnectorListing  the product (metadata, pricing, status, versions)
  ConnectorVersion  immutable source snapshot per release (scan + run)
  SecurityScan      automated + AI-assisted pre-publish scan results
  SandboxRun        container execution telemetry (health + resource usage)
  CommissionLedger  per-sale money movement: gross → 5% fee → escrow → payout
"""
from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models

from aether_shared.utils import utcnow


class TimeStamps(models.Model):
    created_at = models.DateTimeField(default=utcnow, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class SellerProfile(TimeStamps):
    """Marketplace participant. Google Auth ONLY (Directive 3) — the seller
    user is created through the Google social-login flow. Domain ownership is
    verified via Google Workspace / DNS token to prevent fake business
    accounts."""

    VERIFICATION = (("none", "None"), ("pending", "Pending"), ("verified", "Verified"),
                    ("rejected", "Rejected"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField("accounts.User", on_delete=models.CASCADE, related_name="seller_profile")
    display_name = models.CharField(max_length=120, blank=True, default="")
    domain = models.CharField(max_length=253, blank=True, default="")
    domain_verification = models.CharField(max_length=12, choices=VERIFICATION, default="none")
    verification_token = models.CharField(max_length=80, blank=True, default="")
    payout_recipient_code = models.CharField(max_length=64, blank=True, default="",
                                             help_text="Paystack transfer recipient for payouts")
    payout_details = models.JSONField(default=dict, blank=True)
    is_suspended = models.BooleanField(default=False)

    class Meta:
        db_table = "mkt_seller_profile"

    def __str__(self) -> str:
        return f"{self.display_name or self.user_id} ({self.domain_verification})"


class ConnectorListing(TimeStamps):
    """A marketplace product. status: draft → pending → scanning →
    approved | rejected → published → suspended."""

    STATUSES = (
        ("draft", "Draft"), ("pending", "Pending review"), ("scanning", "Security scanning"),
        ("approved", "Approved"), ("rejected", "Rejected"),
        ("published", "Published"), ("suspended", "Suspended"),
    )
    CATEGORIES = (
        ("calendar", "Calendar"), ("video", "Video conferencing"), ("crm", "CRM"),
        ("messaging", "Messaging"), ("payments", "Payments"), ("analytics", "Analytics"),
        ("automation", "Automation"), ("other", "Other"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seller = models.ForeignKey(SellerProfile, on_delete=models.CASCADE, related_name="listings")
    name = models.CharField(max_length=140)
    slug = models.SlugField(max_length=140, unique=True)
    category = models.CharField(max_length=16, choices=CATEGORIES, default="other")
    tagline = models.CharField(max_length=200, blank=True, default="")
    description = models.TextField(blank=True, default="")
    icon = models.CharField(max_length=255, blank=True, default="")
    status = models.CharField(max_length=12, choices=STATUSES, default="draft", db_index=True)
    price_cents = models.PositiveIntegerField(default=0, help_text="One-time or monthly list price (minor units)")
    is_subscription = models.BooleanField(default=False)
    docker_image = models.CharField(max_length=255, blank=True, default="",
                                    help_text="Registry image built by the platform from the submitted source")
    install_count = models.PositiveIntegerField(default=0)
    avg_rating = models.DecimalField(max_digits=3, decimal_places=2, default=0)
    rejection_reason = models.TextField(blank=True, default="")

    class Meta:
        db_table = "mkt_listing"
        ordering = ("-install_count", "-updated_at")
        indexes = [models.Index(fields=["status", "category"], name="mkt_listing_status_cat_idx")]

    def __str__(self) -> str:
        return f"{self.name} ({self.status})"


class ConnectorVersion(TimeStamps):
    """Immutable source snapshot. version string: semver. scan gate: a
    version can only ship when its SecurityScan verdict is 'clean'."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    listing = models.ForeignKey(ConnectorListing, on_delete=models.CASCADE, related_name="versions")
    version = models.CharField(max_length=24)
    source_bundle = models.CharField(max_length=255, blank=True, default="",
                                     help_text="path under VAR_DIR/marketplace_sources/")
    changelog = models.TextField(blank=True, default="")
    manifest = models.JSONField(default=dict, blank=True,
                                help_text="connector.yaml: entrypoint, scopes, resources, sandbox limits")
    is_active = models.BooleanField(default=False)

    class Meta:
        db_table = "mkt_version"
        ordering = ("-created_at",)
        constraints = [models.UniqueConstraint(fields=["listing", "version"],
                                               name="uniq_mkt_listing_version")]

    def __str__(self) -> str:
        return f"{self.listing.slug}@{self.version}"


class SecurityScan(TimeStamps):
    """Pre-publish scan: automated static checks + DeepSeek-assisted review
    of manifest/entrypoint. verdict: clean | flagged | blocked."""

    VERDICTS = (("clean", "Clean"), ("flagged", "Flagged"), ("blocked", "Blocked"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(ConnectorVersion, on_delete=models.CASCADE, related_name="scans")
    automated_findings = models.JSONField(default=list, blank=True)
    ai_review = models.JSONField(default=dict, blank=True,
                                 help_text="DeepSeek verdict + reasoning summary")
    verdict = models.CharField(max_length=10, choices=VERDICTS, default="flagged")
    reviewed_by = models.CharField(max_length=32, default="automated")  # automated | operator
    created_at = models.DateTimeField(default=utcnow, db_index=True)

    class Meta:
        db_table = "mkt_security_scan"
        ordering = ("-created_at",)


class SandboxRun(TimeStamps):
    """One container execution (health check / smoke test). Resource quotas
    come from the version manifest (cpu, memory, network policy)."""

    OUTCOMES = (("ok", "Ok"), ("failed", "Failed"), ("timeout", "Timeout"), ("quota", "Quota exceeded"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(ConnectorVersion, on_delete=models.CASCADE, related_name="runs")
    outcome = models.CharField(max_length=10, choices=OUTCOMES, default="ok")
    container_id = models.CharField(max_length=80, blank=True, default="")
    duration_ms = models.PositiveIntegerField(default=0)
    cpu_seconds = models.DecimalField(max_digits=10, decimal_places=3, default=0)
    memory_peak_mb = models.PositiveIntegerField(default=0)
    network_policy = models.CharField(max_length=16, default="egress-allowlist")
    log_excerpt = models.TextField(blank=True, default="")

    class Meta:
        db_table = "mkt_sandbox_run"
        ordering = ("-created_at",)


class CommissionLedger(TimeStamps):
    """Per-sale money movement. Platform commission = 5%; seller net escrowed
    for 30 days (escrow release runs as a Celery task via Paystack Transfers).

    state: recorded → escrowed → released | refunded | reversed."""

    STATES = (("recorded", "Recorded"), ("escrowed", "In escrow"), ("released", "Released"),
              ("refunded", "Refunded"), ("reversed", "Reversed"))
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    listing = models.ForeignKey(ConnectorListing, on_delete=models.CASCADE, related_name="sales")
    seller = models.ForeignKey(SellerProfile, on_delete=models.CASCADE, related_name="sales")
    buyer_org = models.ForeignKey("orgs.Organization", null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name="marketplace_purchases")
    gross_cents = models.PositiveIntegerField(default=0)
    commission_cents = models.PositiveIntegerField(default=0)
    net_cents = models.PositiveIntegerField(default=0)
    state = models.CharField(max_length=10, choices=STATES, default="recorded", db_index=True)
    paystack_reference = models.CharField(max_length=100, blank=True, default="", db_index=True)
    transfer_reference = models.CharField(max_length=100, blank=True, default="")
    escrow_release_at = models.DateTimeField(help_text="purchase time + 30 days (Directive 3)")
    released_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "mkt_commission_ledger"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.listing.slug}: {self.gross_cents}c net {self.net_cents}c ({self.state})"
