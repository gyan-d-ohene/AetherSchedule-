"""Platform-wide tables: audit, notifications, webhooks, API keys, feature
flags, system settings, legal pages, entitlement metadata, CMS, analytics events,
scheduled reports, payment records, outbox."""
from __future__ import annotations

import uuid

from django.conf import settings
from core.pg_compat import GinIndex
from django.db import models

from aether_shared.enums import (
    CONNECTED_ACCOUNT_STATUSES, INTEGRATION_PROVIDERS, NOTIFICATION_TYPES,
    PAYMENT_STATUSES, REPORT_FORMATS, REPORT_TYPES, WEBHOOK_EVENTS,
)
from aether_shared.utils import utcnow


class AuditLog(models.Model):
    """Org-level immutable audit trail. Full-text searchable via metadata GIN."""

    id = models.BigAutoField(primary_key=True)
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="audit_logs")
    actor_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="audit_logs")
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=64, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "audit_logs"
        indexes = [
            models.Index(fields=["org", "created_at"], name="audit_logs_org_created_idx"),
            models.Index(fields=["actor_user", "created_at"], name="audit_logs_actor_created_idx"),
            GinIndex(fields=["metadata"], name="audit_logs_metadata_gin"),
        ]


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    type = models.CharField(max_length=32, choices=[(v, v) for v in NOTIFICATION_TYPES], default="system")
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "notifications"
        indexes = [models.Index(fields=["user", "created_at"], name="notifications_user_created_idx")]


class NotificationTemplate(models.Model):
    id = models.BigAutoField(primary_key=True)
    key = models.CharField(max_length=64, db_index=True)
    locale = models.CharField(max_length=12, default="en")
    subject = models.CharField(max_length=300)
    body_html = models.TextField(blank=True, default="")
    body_text = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "notification_templates"
        constraints = [models.UniqueConstraint(fields=["key", "locale"], name="notif_templates_key_locale_unique")]


class Webhook(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="webhooks")
    url = models.URLField(max_length=500)
    secret_enc = models.BinaryField(null=True, blank=True)  # Fernet-encrypted signing secret
    secret_hash = models.CharField(max_length=64)           # sha256 for lookup/integrity
    events = models.JSONField(default=list)                 # subset of WEBHOOK_EVENTS
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    # --- v3.2 developer platform ---
    mode = models.CharField(max_length=8, blank=True, default="live")         # live | test
    api_version = models.CharField(max_length=40, blank=True, default="")     # "" = legacy envelope
    last_delivery_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "webhooks"


class WebhookDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    webhook = models.ForeignKey(Webhook, on_delete=models.CASCADE, related_name="deliveries")
    event_type = models.CharField(max_length=64)
    payload = models.JSONField(default=dict)
    response_status = models.IntegerField(null=True, blank=True)
    response_body = models.TextField(blank=True, default="")
    attempts = models.IntegerField(default=0)
    next_retry_at = models.DateTimeField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)
    # --- v3.2 developer platform ---
    status = models.CharField(max_length=16, blank=True, default="",
                              help_text="pending|delivered|failed|dead. Empty = legacy row.")
    mode = models.CharField(max_length=8, blank=True, default="live")
    api_version = models.CharField(max_length=40, blank=True, default="")
    data_json = models.JSONField(default=dict, blank=True, help_text="Structured event data for v2 envelope.")
    last_error = models.TextField(blank=True, default="")

    class Meta:
        db_table = "webhook_deliveries"
        indexes = [
            models.Index(fields=["webhook", "created_at"], name="webhook_deliveries_wh_idx"),
            GinIndex(fields=["payload"], name="webhook_deliveries_payload_gin"),
        ]


class ApiKey(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=120)
    key_prefix = models.CharField(max_length=16, unique=True)
    key_hash = models.CharField(max_length=64, unique=True)
    secret_enc = models.BinaryField(null=True, blank=True)  # Fernet-encrypted raw key (never returned by the API)
    scopes = models.JSONField(default=list)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    # --- v3.2 developer platform (nullable/defaulted: legacy keys stay valid) ---
    kind = models.CharField(max_length=16, blank=True, default="secret")     # secret | publishable
    mode = models.CharField(max_length=8, blank=True, default="live")        # live | test
    version = models.IntegerField(default=1)                                  # rotation counter
    rotated_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="rotated_from")
    rotated_at = models.DateTimeField(null=True, blank=True)
    ip_allowlist = models.JSONField(default=list, blank=True)                 # ["203.0.113.0/24", ...]
    monthly_call_cap = models.IntegerField(default=0, help_text="Per-key monthly call cap. 0 = no cap.")
    rate_tier_override = models.CharField(max_length=16, blank=True, default="")
    dev_plan = models.CharField(max_length=16, blank=True, default="", help_text="Developer plan snapshot at issuance.")
    is_trial = models.BooleanField(default=False)
    trial_until = models.DateTimeField(null=True, blank=True)
    notes = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        db_table = "api_keys"
        indexes = [GinIndex(fields=["scopes"], name="api_keys_scopes_gin")]


class FeatureFlag(models.Model):
    id = models.BigAutoField(primary_key=True)
    key = models.CharField(max_length=64, unique=True)
    description = models.CharField(max_length=255, blank=True, default="")
    is_enabled_globally = models.BooleanField(default=False)
    enabled_org_ids = models.JSONField(default=list, blank=True)
    enabled_user_ids = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "feature_flags"


class SystemSetting(models.Model):
    id = models.BigAutoField(primary_key=True)
    key = models.CharField(max_length=64, unique=True)
    value = models.JSONField(default=dict, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "system_settings"


class LegalPage(models.Model):
    id = models.BigAutoField(primary_key=True)
    slug = models.SlugField(max_length=64, unique=True)  # tos, privacy, ...
    title = models.CharField(max_length=200)
    body_md = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "legal_pages"


class PricingPlan(models.Model):
    """Legacy pricing-catalogue model retained for data compatibility.

    The current entitlement resolver does not use these rows. The seed command
    deactivates legacy records so they are not presented as an active catalogue.
    """

    INTERVALS = (("monthly", "monthly"), ("yearly", "yearly"), ("lifetime", "lifetime"))

    id = models.BigAutoField(primary_key=True)
    slug = models.SlugField(max_length=40, unique=True)   # historical identifiers retained for existing records
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=300, blank=True, default="")
    price_cents = models.IntegerField(default=0)
    currency = models.CharField(max_length=8, default="USD")
    interval = models.CharField(max_length=12, choices=INTERVALS, default="monthly")
    features = models.JSONField(default=list)          # ["Unlimited event types", ...]
    limits = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)    # plan assigned to new orgs
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "pricing_plans"
        ordering = ["sort_order"]


class CmsTestimonial(models.Model):
    id = models.BigAutoField(primary_key=True)
    author = models.CharField(max_length=120)
    org_name = models.CharField(max_length=160, blank=True, default="")
    body = models.TextField()
    is_published = models.BooleanField(default=True)
    sort_order = models.IntegerField(default=0)

    class Meta:
        db_table = "cms_testimonials"
        ordering = ["sort_order"]


class AnalyticsEvent(models.Model):
    """Append-only capture for funnel / cohort / anomaly analysis."""

    id = models.BigAutoField(primary_key=True)
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="analytics_events")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    event_type = models.CharField(max_length=64, db_index=True)
    properties = models.JSONField(default=dict, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=400, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "analytics_events"
        indexes = [
            models.Index(fields=["event_type", "created_at"], name="analytics_et_created_idx"),
            models.Index(fields=["org", "created_at"], name="analytics_org_created_idx"),
            GinIndex(fields=["properties"], name="analytics_properties_gin"),
        ]


class ScheduledReport(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="scheduled_reports")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="scheduled_reports")
    report_type = models.CharField(max_length=32, choices=[(v, v) for v in REPORT_TYPES])
    format = models.CharField(max_length=8, choices=[(v, v) for v in REPORT_FORMATS], default="csv")
    filters = models.JSONField(default=dict, blank=True)
    schedule_cron = models.CharField(max_length=64, blank=True, default="")  # empty = one-shot
    last_run_at = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    output_path = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "scheduled_reports"


class GeneratedReport(models.Model):
    """Download-center record for every produced report/export."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="generated_reports")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="generated_reports")
    report_type = models.CharField(max_length=32)
    format = models.CharField(max_length=8)
    filters = models.JSONField(default=dict, blank=True)
    output_path = models.CharField(max_length=500)
    row_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "generated_reports"


class PaymentRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="payments")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    amount_cents = models.IntegerField()
    currency = models.CharField(max_length=8, default="USD")
    status = models.CharField(max_length=16, choices=[(v, v) for v in PAYMENT_STATUSES], default="pending")
    provider = models.CharField(max_length=32, default="manual")   # manual | paystack
    provider_reference = models.CharField(max_length=255, blank=True, default="")
    purpose = models.CharField(max_length=24, default="booking")   # booking | subscription
    fee_charged_cents = models.IntegerField(default=0)             # retention on cancellation/no-show
    refunded_cents = models.IntegerField(default=0)
    metadata = models.JSONField(default=dict, blank=True)          # provider session refs (checkout ids)
    refunded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "payment_records"
        indexes = [
            models.Index(fields=["org", "status"], name="payments_org_status_idx"),
            models.Index(fields=["provider", "provider_reference"], name="payments_provider_ref_idx"),
        ]


class OutboxEvent(models.Model):
    """Transactional outbox: rows written in the same transaction as domain
    changes, consumed by the process_outbox beat task (emails, webhooks)."""

    id = models.BigAutoField(primary_key=True)
    event_type = models.CharField(max_length=64, db_index=True)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=16, default="pending")    # pending | processed | failed
    attempts = models.IntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "outbox_events"
        indexes = [models.Index(fields=["status", "created_at"], name="outbox_status_created_idx")]


# --------------------------------------------------------------------------------------
# integrations (2.1) — encrypted OAuth accounts, calendar sync state, busy blocks
# --------------------------------------------------------------------------------------


class ConnectedAccount(models.Model):
    """Encrypted OAuth/credential account for one integration provider.

    Secrets (access/refresh tokens, CalDAV passwords) live ONLY in the *_enc
    columns, encrypted with the exact Fernet helpers used for
    apikey_secret_enc / webhook_secret_enc (core.crypto). Health is refreshed
    by the integrations_health Celery sweep.
    """

    PROVIDERS = [(v, v) for v in INTEGRATION_PROVIDERS]
    STATUSES = [(v, v) for v in CONNECTED_ACCOUNT_STATUSES]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="connected_accounts")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="connected_accounts")
    provider = models.CharField(max_length=16, choices=PROVIDERS, db_index=True)
    provider_account_id = models.CharField(max_length=255, blank=True, default="")
    provider_email = models.CharField(max_length=255, blank=True, default="")
    display_name = models.CharField(max_length=255, blank=True, default="")

    access_token_enc = models.BinaryField(null=True, blank=True)
    refresh_token_enc = models.BinaryField(null=True, blank=True)
    token_expires_at = models.DateTimeField(null=True, blank=True)
    scopes = models.JSONField(default=list, blank=True)

    # connection source: direct OAuth (providers.py) or Nango-managed (nango.py)
    SOURCES = [("direct", "direct"), ("nango", "nango")]
    source = models.CharField(max_length=12, choices=SOURCES, default="direct", db_index=True)
    nango_connection_id = models.CharField(max_length=255, blank=True, default="", db_index=True)







    # calendar behavior
    is_primary_write = models.BooleanField(default=False)   # bookings are mirrored here
    check_conflicts = models.BooleanField(default=False)    # external busy blocks slots

    status = models.CharField(max_length=16, choices=STATUSES, default="connected")
    last_health_at = models.DateTimeField(null=True, blank=True)
    last_refresh_error = models.CharField(max_length=500, blank=True, default="")

    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "connected_accounts"
        indexes = [
            models.Index(fields=["org", "provider"], name="conn_acct_org_prov_idx"),
            models.Index(fields=["user", "provider"], name="conn_acct_user_prov_idx"),
        ]

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None and self.status in ("connected", "expired")


class IntegrationErrorLog(models.Model):
    """Per-provider error log for integrations + notification delivery.

    Rows are written by Novu triggers, token refresh failures, sync sweeps
    and webhook handlers so admins can review integration health. Never
    store secrets here — messages are truncated and scrubbed upstream.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=32, db_index=True)
    kind = models.CharField(max_length=48, db_index=True)   # e.g. novu.error, token_refresh_failed
    message = models.CharField(max_length=500, blank=True, default="")
    context = models.JSONField(default=dict, blank=True)
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="integration_errors")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "integration_error_logs"
        indexes = [models.Index(fields=["provider", "created_at"], name="int_err_provider_idx")]


class CalendarSyncState(models.Model):
    """One external calendar of a ConnectedAccount + its sync cursor.

    ``watch_channel_id`` / ``watch_expires_at`` carry Google Calendar push
    channels; Microsoft Graph subscriptions use the same pair plus
    ``watch_resource``. Delta syncs advance ``sync_cursor`` (Google nextSyncToken,
    Microsoft deltaLink, CalDAV sync-token).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(ConnectedAccount, on_delete=models.CASCADE, related_name="calendars")
    external_calendar_id = models.CharField(max_length=500)
    name = models.CharField(max_length=255, blank=True, default="")
    color = models.CharField(max_length=9, default="#4F46E5")
    is_primary = models.BooleanField(default=False)
    check_conflicts = models.BooleanField(default=False)     # include in busy computation
    sync_cursor = models.TextField(blank=True, default="")
    watch_channel_id = models.CharField(max_length=255, blank=True, default="")
    watch_resource = models.CharField(max_length=500, blank=True, default="")
    watch_expires_at = models.DateTimeField(null=True, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_sync_error = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "calendar_sync_states"
        constraints = [
            models.UniqueConstraint(fields=["account", "external_calendar_id"], name="calendar_sync_account_cal_unique"),
        ]


class ExternalBusyBlock(models.Model):
    """Busy windows mirrored from external calendars.

    Written by the backend sync tasks; read by the FastAPI engine's
    availability service (aether_shared.tables.external_busy_blocks) so
    external meetings prevent double-bookings immediately.
    """

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="external_busy_blocks")
    account = models.ForeignKey(ConnectedAccount, null=True, blank=True, on_delete=models.CASCADE, related_name="busy_blocks")
    external_calendar_id = models.CharField(max_length=500, blank=True, default="")
    external_event_uid = models.CharField(max_length=500, blank=True, default="")
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField(db_index=True)
    title = models.CharField(max_length=500, blank=True, default="")
    source = models.CharField(max_length=16, blank=True, default="google")
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "external_busy_blocks"
        indexes = [
            models.Index(fields=["user", "starts_at", "ends_at"], name="external_busy_user_range_idx"),
        ]


# --------------------------------------------------------------------------------------
# Aether X — conversational + autonomous AI assistant
# --------------------------------------------------------------------------------------

AETHER_X_TIERS = ("guidance", "full", "org")


class AetherChatSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="aether_sessions")
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="aether_sessions")
    title = models.CharField(max_length=200, default="New conversation")
    pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    archived_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "aether_chat_sessions"
        ordering = ["-pinned", "-updated_at"]

    def title_from(self, text: str) -> None:
        if self.title == "New conversation" and text:
            self.title = text.strip()[:80]
            self.save(update_fields=["title"])


class AetherChatMessage(models.Model):
    ROLES = (("user", "user"), ("assistant", "assistant"), ("system", "system"))

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(AetherChatSession, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=12, choices=ROLES)
    content = models.TextField(blank=True, default="")
    tool_calls = models.JSONField(default=list, blank=True)      # trace of tools used
    steps = models.JSONField(default=list, blank=True)           # reasoning status pills
    confirmation = models.JSONField(null=True, blank=True)       # pending destructive-action card
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "aether_chat_messages"
        ordering = ["created_at"]


class AetherAutonomousRule(models.Model):
    """Background automation rule executed under organization policy."""

    KINDS = (
        ("auto_promote_waitlist", "auto_promote_waitlist"),
        ("conflict_guard", "conflict_guard"),
        ("no_show_recovery", "no_show_recovery"),
        ("pre_meeting_briefs", "pre_meeting_briefs"),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="aether_autonomous_rules")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="aether_autonomous_rules")
    kind = models.CharField(max_length=32, choices=KINDS)
    config = models.JSONField(default=dict, blank=True)
    is_enabled = models.BooleanField(default=False)
    last_run_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "aether_autonomous_rules"
        constraints = [
            models.UniqueConstraint(fields=["org", "kind"], name="aether_rule_org_kind_unique"),
        ]


class AetherAutonomousAction(models.Model):
    """Immutable activity log of every background action Aether X took."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    rule = models.ForeignKey(AetherAutonomousRule, null=True, blank=True, on_delete=models.SET_NULL, related_name="actions")
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="aether_actions")
    action_type = models.CharField(max_length=64)
    reason = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, default="executed")   # executed | undone | failed
    undo_payload = models.JSONField(default=dict, blank=True)      # one-click undo data
    undone_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "aether_autonomous_actions"
        ordering = ["-created_at"]


# --------------------------------------------------------------------------------------
# group meeting polls, WhatsApp sessions, workflows, SMS quota
# --------------------------------------------------------------------------------------


class WhatsAppSession(models.Model):
    """Two-way conversational state for one WhatsApp number per org."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="whatsapp_sessions")
    phone = models.CharField(max_length=32, db_index=True)
    context = models.JSONField(default=dict, blank=True)   # {"stage": "reschedule_pick", "booking_id": ...}
    booking = models.ForeignKey("scheduling.Booking", null=True, blank=True, on_delete=models.SET_NULL, related_name="whatsapp_sessions")
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "whatsapp_sessions"
        constraints = [models.UniqueConstraint(fields=["org", "phone"], name="whatsapp_session_org_phone_unique")]


class SmsUsage(models.Model):
    """Monthly SMS counters enforcing the per-plan sms_reminders_quota."""

    id = models.BigAutoField(primary_key=True)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="sms_usage")
    period = models.CharField(max_length=7)          # "YYYY-MM"
    sent = models.IntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "sms_usage"
        constraints = [models.UniqueConstraint(fields=["org", "period"], name="sms_usage_org_period_unique")]


class WorkflowRun(models.Model):
    """One executed (or scheduled) workflow step for a booking."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="workflow_runs")
    booking = models.ForeignKey("scheduling.Booking", on_delete=models.CASCADE, related_name="workflow_runs")
    step_key = models.CharField(max_length=64)       # reminder_24h / reminder_1h / followup / no_show_recovery
    channel = models.CharField(max_length=16, default="email")   # email | sms | whatsapp
    status = models.CharField(max_length=16, default="scheduled")  # scheduled | sent | skipped | failed
    scheduled_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "workflow_runs"
        indexes = [
            models.Index(fields=["org", "status", "scheduled_at"], name="workflow_runs_sweep_idx"),
            models.Index(fields=["booking", "step_key"], name="workflow_runs_booking_step_idx"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["booking", "step_key", "channel"], name="workflow_run_booking_step_channel_unique"),
        ]


class MigrationImport(models.Model):
    """Result record of a Calendly / Cal.com importer run."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="migration_imports")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="migration_imports")
    source = models.CharField(max_length=16)            # calendly | cal_com
    source_url = models.CharField(max_length=500, blank=True, default="")
    imported_event_types = models.IntegerField(default=0)
    imported_schedules = models.IntegerField(default=0)
    imported_questions = models.IntegerField(default=0)
    warnings = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "migration_imports"
        ordering = ["-created_at"]
