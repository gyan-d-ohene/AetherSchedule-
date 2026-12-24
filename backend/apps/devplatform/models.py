"""Developer Platform models.

Everything here is additive: new tables plus (in apps.platform migrations)
nullable/defaulted columns on ApiKey, Webhook and WebhookDelivery. No existing
column changes type, no row is rewritten — safe forward migration.

Test/sandbox isolation: devplatform-owned mutable objects carry `mode`
(live|test). Test keys (sk_test_*) only touch mode="test" rows; live keys only
touch mode="live" rows. Sandbox bookings live in SandboxBooking (never in the
production bookings table), so test traffic can never create real bookings,
notifications, payments or live webhooks.
"""
from __future__ import annotations

import uuid

from django.conf import settings
from core.pg_compat import GinIndex
from django.db import models

from aether_shared.utils import utcnow

API_VERSION_DEFAULT = "2026-12-01"


class TimeStamped(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        abstract = True


class ApiRequestLog(models.Model):
    """Request Log dashboard source: every /api/v1/dev/* call (feature 45)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_request_logs")
    api_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="dev_request_logs")
    oauth_app = models.ForeignKey("devplatform.OAuthApplication", null=True, blank=True, on_delete=models.SET_NULL, related_name="dev_request_logs")
    connector = models.ForeignKey("devplatform.McpConnector", null=True, blank=True, on_delete=models.SET_NULL, related_name="dev_request_logs")
    request_id = models.CharField(max_length=40, db_index=True)
    method = models.CharField(max_length=8)
    path = models.CharField(max_length=300)
    status = models.IntegerField(default=0)
    duration_ms = models.IntegerField(default=0)
    error_code = models.CharField(max_length=64, blank=True, default="")
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True, default="")
    mode = models.CharField(max_length=8, default="live")
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "dev_request_logs"
        indexes = [
            models.Index(fields=["org", "created_at"], name="dev_reqlog_org_ts_idx"),
            models.Index(fields=["api_key", "created_at"], name="dev_reqlog_key_ts_idx"),
        ]


class IdempotencyRecord(models.Model):
    """Idempotency keys on mutating developer endpoints (feature 9)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_idempotency")
    key = models.CharField(max_length=255)
    request_hash = models.CharField(max_length=64)
    endpoint = models.CharField(max_length=200)
    response_status = models.IntegerField(default=0)
    response_body = models.JSONField(default=dict)
    mode = models.CharField(max_length=8, default="live")
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "dev_idempotency"
        constraints = [
            models.UniqueConstraint(fields=["org", "key"], name="dev_idem_org_key_uq"),
        ]


class UsageHour(models.Model):
    """Metering pipeline rollup (feature 70): per-org/per-key/per-endpoint-group
    hourly counters. Live increments go to Redis; the flush task lands them here."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_usage_hours")
    api_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.CASCADE, related_name="dev_usage_hours")
    hour = models.DateTimeField(db_index=True)
    endpoint_group = models.CharField(max_length=64, default="other")
    calls = models.IntegerField(default=0)
    errors = models.IntegerField(default=0)
    latency_p95_ms = models.IntegerField(default=0)
    mode = models.CharField(max_length=8, default="live")

    class Meta:
        db_table = "dev_usage_hours"
        constraints = [
            models.UniqueConstraint(fields=["org", "api_key", "hour", "endpoint_group", "mode"], name="dev_usage_uq"),
        ]


class OveragePeriod(models.Model):
    """Overage billing periods (features 72/73): one open row per org/month."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_overage_periods")
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    included_calls = models.IntegerField(default=0)
    metered_calls = models.IntegerField(default=0)
    unit_price_micros = models.IntegerField(default=0)
    overage_mode = models.CharField(max_length=24, default="hard_stop")
    status = models.CharField(max_length=16, default="open")  # open | closed | invoiced
    amount_micros = models.BigIntegerField(default=0)
    currency = models.CharField(max_length=8, default="USD")
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_overage_periods"
        constraints = [
            models.UniqueConstraint(fields=["org", "period_start"], name="dev_overage_org_period_uq"),
        ]


class QuotaAlert(models.Model):
    """80%/100% quota alerts (feature 76) — de-duplicated per org/period."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_quota_alerts")
    threshold = models.IntegerField()  # 80 | 100
    period_start = models.DateTimeField()
    used_calls = models.IntegerField(default=0)
    included_calls = models.IntegerField(default=0)
    notified_at = models.DateTimeField(default=utcnow)
    channels = models.JSONField(default=list)  # ["email", "webhook"]

    class Meta:
        db_table = "dev_quota_alerts"
        constraints = [
            models.UniqueConstraint(fields=["org", "threshold", "period_start"], name="dev_quota_alert_uq"),
        ]


class OAuthApplication(TimeStamped):
    """OAuth 2.0 clients (features 16-18) and marketplace app registrations (81)."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_oauth_apps")
    developer = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="dev_oauth_apps")
    name = models.CharField(max_length=140)
    slug = models.SlugField(max_length=100, unique=True)
    description = models.TextField(blank=True, default="")
    homepage_url = models.CharField(max_length=300, blank=True, default="")
    logo_url = models.CharField(max_length=400, blank=True, default="")
    client_id = models.CharField(max_length=40, unique=True)
    client_secret_hash = models.CharField(max_length=64)
    client_secret_enc = models.BinaryField(null=True, blank=True)
    is_confidential = models.BooleanField(default=True)
    redirect_uris = models.JSONField(default=list)
    scopes = models.JSONField(default=list)
    app_type = models.CharField(max_length=16, default="api")  # api | marketplace | agent
    status = models.CharField(max_length=16, default="pending")  # pending|approved|rejected|suspended
    review_notes = models.TextField(blank=True, default="")
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    category = models.CharField(max_length=40, blank=True, default="")
    tagline = models.CharField(max_length=160, blank=True, default="")
    embed_url = models.CharField(max_length=400, blank=True, default="")
    revenue_share_pct = models.IntegerField(default=0)
    install_count = models.IntegerField(default=0)
    is_verified = models.BooleanField(default=False)
    data_deletion_url = models.CharField(max_length=400, blank=True, default="")
    created_at_field = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "dev_oauth_apps"


class OAuthGrant(TimeStamped):
    """Authorization-code grants (feature 17) — short-lived, single-use."""

    application = models.ForeignKey(OAuthApplication, on_delete=models.CASCADE, related_name="grants")
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_oauth_grants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="dev_oauth_grants")
    code_hash = models.CharField(max_length=64, unique=True)
    scopes = models.JSONField(default=list)
    redirect_uri = models.CharField(max_length=500)
    code_challenge = models.CharField(max_length=128, blank=True, default="")
    code_challenge_method = models.CharField(max_length=16, blank=True, default="")
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_oauth_grants"


class OAuthAccessToken(TimeStamped):
    """Issued access + refresh tokens, hashed at rest, scope-bounded.

    Refresh rotation (RFC 6819 §5.2.2.2 reuse detection): every refresh marks
    the old row ``rotated``; replaying an already-rotated refresh token revokes
    the client's active tokens. ``previous_token_hash`` links the successor to
    the refresh token it replaced, so a token family can be traced per row.
    """

    application = models.ForeignKey(OAuthApplication, null=True, blank=True, on_delete=models.CASCADE, related_name="tokens")
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_oauth_tokens")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="dev_oauth_tokens")
    token_prefix = models.CharField(max_length=24, unique=True)
    token_hash = models.CharField(max_length=64, unique=True)
    refresh_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    previous_token_hash = models.CharField(max_length=64, blank=True, default="", db_index=True,
                                           help_text="refresh_hash of the token row this one replaced.")
    rotated = models.BooleanField(default=False,
                                  help_text="True once this row's refresh token has been exchanged (single use).")
    token_type = models.CharField(max_length=24, default="authorization_code")  # authorization_code|client_credentials|refresh
    scopes = models.JSONField(default=list)
    mode = models.CharField(max_length=8, default="live")
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_oauth_tokens"


class ConsentRecord(TimeStamped):
    """Consent ledger (feature 43): who authorized which app/connector, when, scope."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_consent_records")
    actor_type = models.CharField(max_length=16)  # user|agent|operator
    actor_id = models.CharField(max_length=64, blank=True, default="")
    subject = models.CharField(max_length=64)     # oauth_app|mcp_connector|api_key
    subject_id = models.CharField(max_length=64)
    subject_name = models.CharField(max_length=160, blank=True, default="")
    scopes = models.JSONField(default=list)
    action = models.CharField(max_length=16)      # granted|revoked|updated
    ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        db_table = "dev_consent_records"
        indexes = [models.Index(fields=["org", "created_at"], name="dev_consent_org_ts_idx")]


class JwtSigningKey(models.Model):
    """JWT signing keys with kid rotation (feature 20). Private halves are
    Fernet-encrypted at rest; retired keys verify old tokens only."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kid = models.CharField(max_length=32, unique=True)
    algorithm = models.CharField(max_length=10, default="HS256")
    public_jwk = models.JSONField(default=dict)
    private_enc = models.BinaryField(null=True, blank=True)
    status = models.CharField(max_length=12, default="active")  # active|retired|revoked
    activated_at = models.DateTimeField(default=utcnow)
    retired_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_jwt_keys"


class McpConnector(TimeStamped):
    """AI agent / MCP connectors (features 56-59, 26-33 of agents section).
    Per-connection bearer token, revocable instantly (kill switch, 42)."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_mcp_connectors")
    name = models.CharField(max_length=140)
    slug = models.SlugField(max_length=120)
    token_prefix = models.CharField(max_length=24, unique=True)
    token_hash = models.CharField(max_length=64)
    token_enc = models.BinaryField(null=True, blank=True)
    scopes = models.JSONField(default=list)
    status = models.CharField(max_length=12, default="active")  # active|revoked|suspended
    mode = models.CharField(max_length=8, default="live")
    vendor = models.CharField(max_length=120, blank=True, default="")
    agent_kind = models.CharField(max_length=24, default="assistant")  # assistant|workflow|slack|custom
    rate_tier = models.CharField(max_length=16, default="agent")  # agent (burst-friendly) | standard
    require_confirmation = models.BooleanField(default=True)
    confirmation_timeout_minutes = models.IntegerField(default=15)
    quiet_hours = models.JSONField(default=list)      # [{"days":[0..6], "start":"22:00", "end":"07:00", "tz":"UTC"}]
    allowed_event_types = models.JSONField(default=list)  # [] = all
    max_bookings_per_day = models.IntegerField(default=0)  # 0 = unlimited
    is_public_directory = models.BooleanField(default=False)
    slack_team_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    slack_signing_secret_enc = models.BinaryField(null=True, blank=True)  # Slack app signing secret
    last_used_at = models.DateTimeField(null=True, blank=True)
    bookings_created = models.IntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        db_table = "dev_mcp_connectors"
        constraints = [
            models.UniqueConstraint(fields=["org", "slug"], name="dev_mcp_org_slug_uq"),
        ]


class McpActionLog(TimeStamped):
    """Audit trail: every agent action attributed to its connector (feature 41/26)."""

    connector = models.ForeignKey(McpConnector, on_delete=models.CASCADE, related_name="action_logs")
    action = models.CharField(max_length=64)
    booking_id = models.CharField(max_length=64, blank=True, default="")
    payload = models.JSONField(default=dict)
    result_status = models.CharField(max_length=16, default="ok")  # ok|error|blocked
    error_code = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "dev_mcp_action_logs"
        indexes = [models.Index(fields=["connector", "created_at"], name="dev_mcp_act_conn_ts_idx")]


class PendingConfirmation(TimeStamped):
    """Conversation-side 'confirm before booking' buffer (feature 63)."""

    connector = models.ForeignKey(McpConnector, on_delete=models.CASCADE, related_name="pending_confirmations")
    intent = models.JSONField(default=dict)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    consumed_at = models.DateTimeField(null=True, blank=True)
    booking_id = models.CharField(max_length=64, blank=True, default="")

    class Meta:
        db_table = "dev_mcp_confirmations"


class SandboxBooking(TimeStamped):
    """Isolated test-mode bookings (features 15/35). Mirrors the booking shape;
    never touches the production bookings table, calendars, payments or email."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_sandbox_bookings")
    api_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    event_type_name = models.CharField(max_length=160, blank=True, default="")
    start = models.DateTimeField()
    end = models.DateTimeField()
    timezone = models.CharField(max_length=64, default="UTC")
    status = models.CharField(max_length=24, default="confirmed")
    attendee_name = models.CharField(max_length=160, blank=True, default="")
    attendee_email = models.CharField(max_length=255, blank=True, default="")
    answers = models.JSONField(default=dict)
    source = models.CharField(max_length=24, default="api")  # api|agent|playground
    created_by_connector = models.ForeignKey(McpConnector, null=True, blank=True, on_delete=models.SET_NULL, related_name="sandbox_bookings")

    class Meta:
        db_table = "dev_sandbox_bookings"
        indexes = [models.Index(fields=["org", "start"], name="dev_sandbox_org_start_idx")]


class EventSchema(TimeStamped):
    """Webhook event schema registry (feature 97) — versioned payloads."""

    event = models.CharField(max_length=64, db_index=True)
    version = models.CharField(max_length=16, default="1.0")
    schema = models.JSONField(default=dict)
    deprecated = models.BooleanField(default=False)
    sunset_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_event_schemas"
        constraints = [
            models.UniqueConstraint(fields=["event", "version"], name="dev_event_schema_uq"),
        ]


class StatusIncident(TimeStamped):
    """Status page incidents (feature 50)."""

    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    severity = models.CharField(max_length=16, default="minor")  # maintenance|minor|major|critical
    status = models.CharField(max_length=16, default="investigating")  # investigating|identified|monitoring|resolved
    components = models.JSONField(default=list)
    started_at = models.DateTimeField(default=utcnow)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_status_incidents"
        ordering = ["-started_at"]


class UptimeSample(TimeStamped):
    """Historical uptime (features 50/94): hourly ok/latency per service."""

    service = models.CharField(max_length=40, db_index=True)
    hour = models.DateTimeField()
    checks = models.IntegerField(default=0)
    failures = models.IntegerField(default=0)
    latency_p95_ms = models.IntegerField(default=0)

    class Meta:
        db_table = "dev_uptime_samples"
        constraints = [models.UniqueConstraint(fields=["service", "hour"], name="dev_uptime_svc_hour_uq")]


class MaintenanceWindow(TimeStamped):
    """Scheduled maintenance announcements (feature 96)."""

    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    components = models.JSONField(default=list)
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()

    class Meta:
        db_table = "dev_maintenance_windows"
        ordering = ["-start_at"]


class ChangelogEntry(TimeStamped):
    """Changelog + breaking-change feed (feature 49)."""

    version = models.CharField(max_length=40, unique=True)
    title = models.CharField(max_length=200)
    body_md = models.TextField(blank=True, default="")
    breaking = models.BooleanField(default=False)
    api_version = models.CharField(max_length=40, default=API_VERSION_DEFAULT)
    published_at = models.DateTimeField(default=utcnow)

    class Meta:
        db_table = "dev_changelog"
        ordering = ["-published_at"]


class MarketplaceInstall(TimeStamped):
    """App installs (features 81/84): consented scopes, uninstall + deletion."""

    app = models.ForeignKey(OAuthApplication, on_delete=models.CASCADE, related_name="installs")
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_app_installs")
    installed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    scopes = models.JSONField(default=list)
    status = models.CharField(max_length=16, default="active")  # active|uninstalled
    uninstalled_at = models.DateTimeField(null=True, blank=True)
    data_deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_app_installs"
        constraints = [models.UniqueConstraint(fields=["app", "org"], name="dev_install_app_org_uq")]


class AppUsageDaily(TimeStamped):
    """App analytics (feature 86): installs/active users/API calls per app/day."""

    app = models.ForeignKey(OAuthApplication, on_delete=models.CASCADE, related_name="usage_daily")
    day = models.DateField(db_index=True)
    api_calls = models.IntegerField(default=0)
    active_orgs = models.IntegerField(default=0)
    installs = models.IntegerField(default=0)
    uninstalls = models.IntegerField(default=0)

    class Meta:
        db_table = "dev_app_usage_daily"
        constraints = [models.UniqueConstraint(fields=["app", "day"], name="dev_app_usage_uq")]


class PayoutEntry(TimeStamped):
    """Revenue share payouts for paid marketplace apps (features 78/87)."""

    app = models.ForeignKey(OAuthApplication, on_delete=models.CASCADE, related_name="payouts")
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_payouts")  # developer org
    period_start = models.DateField()
    period_end = models.DateField()
    gross_micros = models.BigIntegerField(default=0)
    share_pct = models.IntegerField(default=0)
    amount_micros = models.BigIntegerField(default=0)
    currency = models.CharField(max_length=8, default="USD")
    status = models.CharField(max_length=16, default="pending")  # pending|paid|reversed
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_payouts"


class DeveloperProfile(TimeStamped):
    """Developer profiles + verified badge (feature 85)."""

    org = models.OneToOneField("orgs.Organization", on_delete=models.CASCADE, related_name="dev_profile")
    display_name = models.CharField(max_length=160)
    bio = models.TextField(blank=True, default="")
    website = models.CharField(max_length=300, blank=True, default="")
    verified = models.BooleanField(default=False)
    badge = models.CharField(max_length=32, blank=True, default="")  # "" | verified | partner
    onboarded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_profiles"


class ApiKeyAnomaly(TimeStamped):
    """Anomaly alerts (feature 23): leaked keys, unusual geo, volume spikes."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_key_anomalies")
    api_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="anomalies")
    kind = models.CharField(max_length=32)  # volume_spike|unusual_geo|leak_suspected|error_rate
    detail = models.JSONField(default=dict)
    severity = models.CharField(max_length=12, default="warn")  # warn|critical
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "dev_key_anomalies"
        indexes = [models.Index(fields=["org", "created_at"], name="dev_anomaly_org_ts_idx")]


class CircuitBreakerState(models.Model):
    """Durable mirror of Redis circuit-breaker state for ops dashboards."""

    name = models.CharField(max_length=64, primary_key=True)
    state = models.CharField(max_length=12, default="closed")  # closed|open|half_open
    failures = models.IntegerField(default=0)
    last_failure_at = models.DateTimeField(null=True, blank=True)
    opened_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "dev_circuit_breakers"


class SchedulingLink(TimeStamped):
    """Single-use / prefilled / expiring scheduling links API (feature 31)."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_scheduling_links")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True, on_delete=models.CASCADE, related_name="dev_scheduling_links")
    slug = models.CharField(max_length=64, unique=True)
    max_uses = models.IntegerField(default=1)
    uses = models.IntegerField(default=0)
    expires_at = models.DateTimeField(null=True, blank=True)
    prefill = models.JSONField(default=dict)   # {name, email, answers, timezone}
    mode = models.CharField(max_length=8, default="live")
    created_by_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        db_table = "dev_scheduling_links"


class SlotHold(TimeStamped):
    """Temporary slot reservations (feature 33) — devplatform side of the
    engine hold: reserves logical availability for `ttl` seconds."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_slot_holds")
    event_type = models.ForeignKey("scheduling.EventType", null=True, blank=True, on_delete=models.CASCADE, related_name="dev_slot_holds")
    start = models.DateTimeField()
    end = models.DateTimeField()
    ttl_seconds = models.IntegerField(default=300)
    expires_at = models.DateTimeField(db_index=True)
    released_at = models.DateTimeField(null=True, blank=True)
    converted_booking_id = models.CharField(max_length=64, blank=True, default="")
    mode = models.CharField(max_length=8, default="live")
    created_by_key = models.ForeignKey("platform.ApiKey", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        db_table = "dev_slot_holds"
        indexes = [models.Index(fields=["org", "expires_at"], name="dev_holds_org_exp_idx")]


class Coupon(TimeStamped):
    """Coupons for paid bookings (feature 39) — devplatform-owned, applied by
    the public checkout when present."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_coupons")
    code = models.CharField(max_length=40)
    kind = models.CharField(max_length=12, default="percent")  # percent|fixed
    value = models.IntegerField(default=0)  # percent (0-100) or fixed in minor units
    currency = models.CharField(max_length=8, default="USD")
    max_redemptions = models.IntegerField(default=0)  # 0 = unlimited
    redemptions = models.IntegerField(default=0)
    expires_at = models.DateTimeField(null=True, blank=True)
    active = models.BooleanField(default=True)
    mode = models.CharField(max_length=8, default="live")

    class Meta:
        db_table = "dev_coupons"
        constraints = [models.UniqueConstraint(fields=["org", "code"], name="dev_coupon_org_code_uq")]


class WebhookEventOutbox(TimeStamped):
    """Developer webhook emissions targeting MarketplaceApp / agent endpoints,
    routed through the signed delivery pipeline with retries + DLQ."""

    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="dev_webhook_outbox")
    event = models.CharField(max_length=64, db_index=True)
    payload = models.JSONField(default=dict)
    mode = models.CharField(max_length=8, default="live")
    delivered = models.BooleanField(default=False)
    attempts = models.IntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    available_at = models.DateTimeField(default=utcnow)

    class Meta:
        db_table = "dev_webhook_outbox"
        indexes = [models.Index(fields=["org", "event", "delivered"], name="dev_outbox_org_evt_idx")]


class RetryPolicy(models.Model):
    """Exponential backoff schedule for webhook deliveries (feature 7)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=64, unique=True)
    backoff_seconds = models.JSONField(default=list)
    max_attempts = models.IntegerField(default=8)
    is_default = models.BooleanField(default=False)

    class Meta:
        db_table = "dev_retry_policies"


DEFAULT_RETRY_BACKOFF = [30, 60, 120, 300, 900, 3600, 21600, 86400]  # 30s → 1d
