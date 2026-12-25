"""Billing models — subscriptions, AI usage ledger, credit top-ups, webhook audit.

  Subscription   one per Organization; tier + Paystack state + current period
  AiUsageLog     EVERY DeepSeek call lands here (platform AI, Aether X,
                 operator copilot, CC agent, support bots) — the single
                 source of truth for token accounting and transparency
  AiCreditPack   purchased top-ups ($0.05 / 1k requests); expire at the end
                 of the billing cycle in which they were bought
  BillingEvent   raw Paystack webhook ledger (idempotent processing)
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


class Subscription(TimeStamps):
    """Paystack-backed subscription state for one business (Organization).

    Tier catalog lives in apps.billing.tiers (deployment defaults in
    settings.SUBSCRIPTION_TIERS). Free is not a Paystack state — it is the
    absence of an active paid subscription.
    """

    TIERS = tuple((k, v["label"]) for k, v in settings.SUBSCRIPTION_TIERS.items())
    STATUSES = (
        ("active", "Active"),
        ("past_due", "Past due"),
        ("canceled", "Canceled"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.OneToOneField("orgs.Organization", on_delete=models.CASCADE, related_name="subscription")
    tier = models.CharField(max_length=16, choices=TIERS, default="free")
    status = models.CharField(max_length=12, choices=STATUSES, default="canceled")

    paystack_customer_code = models.CharField(max_length=64, blank=True, default="")
    paystack_subscription_code = models.CharField(max_length=64, blank=True, default="")
    paystack_email_token = models.CharField(max_length=128, blank=True, default="")
    authorization = models.JSONField(default=dict, blank=True)  # card auth for future charges

    current_period_start = models.DateTimeField(null=True, blank=True)
    current_period_end = models.DateTimeField(null=True, blank=True)
    next_billing_date = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "aether_subscription"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.org.slug}: {self.tier} ({self.status})"

    @property
    def is_ai_capable(self) -> bool:
        return self.status == "active" and tiers().get(self.tier, {}).get("ai_enabled", False)


def tiers() -> dict:
    from apps.billing.tiers import tier_catalog

    return tier_catalog()


class AiUsageLog(TimeStamps):
    """One row per AI completion across EVERY surface. Surface codes:
    app | web | aether_x | admin_copilot | concierge | cc_agent |
    support_email | support_whatsapp | support_voice | scan_review |
    memory | knowledge | summary."""

    SURFACES = (
        ("app", "Mobile app"), ("web", "Web"), ("aether_x", "Aether X"),
        ("admin_copilot", "Operator copilot"), ("concierge", "Concierge"),
        ("cc_agent", "Customer Close agent"), ("support_email", "Support email bot"),
        ("support_whatsapp", "Support WhatsApp bot"), ("support_voice", "Support voice bot"),
        ("scan_review", "Marketplace scan review"), ("memory", "Memory extraction"),
        ("knowledge", "Knowledge summarisation"), ("summary", "Conversation summary"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.SET_NULL,
                            related_name="ai_usage")
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="ai_usage")
    surface = models.CharField(max_length=24, choices=SURFACES, default="app")
    model = models.CharField(max_length=64, default="")
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    total_tokens = models.PositiveIntegerField(default=0)
    latency_ms = models.PositiveIntegerField(default=0)
    conversation_id = models.CharField(max_length=64, blank=True, default="")
    message_id = models.CharField(max_length=64, blank=True, default="")
    credit_pack = models.ForeignKey("AiCreditPack", null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="usage_rows",
                                    help_text="Set when this call consumed purchased top-up credits.")

    class Meta:
        db_table = "aether_ai_usage_log"
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["org", "-created_at"], name="ai_usage_org_created_idx"),
            models.Index(fields=["user", "-created_at"], name="ai_usage_user_created_idx"),
            models.Index(fields=["surface", "-created_at"], name="ai_usage_surface_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.surface}:{self.total_tokens}t ({self.model})"


class AiCreditPack(TimeStamps):
    """Purchased AI credits — $0.05 per 1k requests, consumed only AFTER the
    plan's monthly allowance is exhausted, expiring at the end of the billing
    cycle in which they were purchased (never rolls over)."""

    STATUSES = (("pending", "Pending payment"), ("active", "Active"), ("expired", "Expired"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="ai_credit_packs")
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL)
    requests_purchased = models.PositiveIntegerField(help_text="Units of 1,000 requests.")
    credits_remaining = models.PositiveIntegerField(default=0)
    amount_paid = models.PositiveIntegerField(default=0, help_text="Minor units (kobo).")
    paystack_reference = models.CharField(max_length=100, blank=True, default="", db_index=True)
    status = models.CharField(max_length=12, choices=STATUSES, default="pending")
    expires_at = models.DateTimeField(null=True, blank=True)
    activated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "aether_ai_credit_pack"
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.org.slug}: {self.credits_remaining}/{self.requests_purchased}k credits"


class BillingEvent(TimeStamps):
    """Raw Paystack webhook ledger — every delivery is stored once and
    processed idempotently (reference+type unique)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=80, db_index=True)
    reference = models.CharField(max_length=120, blank=True, default="")
    payload = models.JSONField(default=dict)
    processed = models.BooleanField(default=False)
    processing_error = models.TextField(blank=True, default="")

    class Meta:
        db_table = "aether_billing_event"
        ordering = ("-created_at",)
        constraints = [models.UniqueConstraint(fields=["event_type", "reference"],
                                               name="uniq_billing_event_ref")]

    def __str__(self) -> str:
        return f"{self.event_type}:{self.reference or '-'}"
