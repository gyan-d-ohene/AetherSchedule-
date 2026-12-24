"""SQLAlchemy 2.x Core table definitions mirroring the Django schema exactly.

Django owns migrations; this metadata binds the FastAPI engine to the same
PostgreSQL schema so the two backends CANNOT drift. Column names, types and
defaults match apps/*/models.py 1:1 (db_table / db_column respected).
Exclusion constraints and GIN indexes are created by Django migrations and
therefore intentionally absent here — they exist in the database regardless.
"""
from __future__ import annotations

from datetime import timezone as _tz

import uuid

from sqlalchemy import (
    BigInteger,
    LargeBinary,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    Time,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    and_,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSTZRANGE
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.sql import func

def _utcnow():
    from datetime import datetime, timezone as _tz

    return datetime.now(_tz.utc)


NAMING = {"ix": "ix_%(column_0_label)s"}


class Base(DeclarativeBase):
    pass


def _dt() -> Mapped:
    return mapped_column(DateTime(timezone=True))


def _now() -> Mapped:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), default=_utcnow)


metadata = Base.metadata

# --- accounts ---------------------------------------------------------------

users = Table(
    "users", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("password", String(128)),
    Column("last_login", DateTime(timezone=True), nullable=True),
    Column("is_superuser", Boolean, nullable=False, server_default=text("false")),
    Column("email", String(254), nullable=False, unique=True),
    Column("full_name", String(120), server_default=text("''")),
    Column("display_name", String(120), server_default=text("''")),
    Column("avatar", String(255), server_default=text("''")),
    Column("bio", Text, server_default=text("''")),
    Column("contact_email", String(254), server_default=text("''")),
    Column("phone", String(32), server_default=text("''")),
    Column("public_slug", String(80), nullable=True, unique=True),  # /book/<org>/<user-slug> (Django-migrated)
    Column("job_title", String(120), server_default=text("''")),
    Column("company", String(120), server_default=text("''")),
    Column("timezone", String(64), server_default=text("'UTC'")),
    Column("language", String(12), server_default=text("'en'")),
    Column("date_format", String(12), server_default=text("'iso'")),
    Column("time_format", String(4), server_default=text("'24h'")),
    Column("week_start", SmallInteger, server_default=text("1")),
    Column("profile_visibility", String(12), server_default=text("'public'")),
    Column("email_verified", Boolean, server_default=text("false")),
    Column("is_2fa_enabled", Boolean, server_default=text("false")),
    Column("twofa_secret_enc", LargeBinary, nullable=True),
    Column("twofa_confirmed_at", DateTime(timezone=True), nullable=True),
    Column("recovery_codes", JSONB, server_default=text("'[]'::jsonb")),
    Column("is_platform_admin", Boolean, server_default=text("false")),
    Column("is_staff", Boolean, server_default=text("false")),
    Column("is_active", Boolean, server_default=text("true")),
    Column("is_suspended", Boolean, server_default=text("false")),
    Column("suspended_at", DateTime(timezone=True), nullable=True),
    Column("suspension_reason", String(255), server_default=text("''")),
    Column("tos_accepted_at", DateTime(timezone=True), nullable=True),
    Column("privacy_accepted_at", DateTime(timezone=True), nullable=True),
    Column("calendar_feed_token", Uuid, nullable=False, unique=True),
    Column("failed_login_count", Integer, server_default=text("0")),
    Column("locked_until", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

user_sessions = Table(
    "user_sessions", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("family_id", Uuid, nullable=False),
    Column("refresh_token_hash", String(64), nullable=False, unique=True),
    Column("device", String(120), server_default=text("''")),
    Column("user_agent", String(400), server_default=text("''")),
    Column("ip", String(45), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("last_seen_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    Column("replaced_by_id", Uuid, nullable=True),
)

auth_tokens = Table(
    "auth_tokens", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("purpose", String(24), nullable=False),
    Column("token_hash", String(64), nullable=False, unique=True),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("used_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

# --- orgs ---------------------------------------------------------------------

organizations = Table(
    "organizations", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("name", String(160), nullable=False),
    Column("slug", String(80), nullable=False, unique=True),
    Column("description", Text, server_default=text("''")),
    Column("logo", String(255), server_default=text("''")),
    Column("primary_color", String(9), server_default=text("'#4F46E5'")),
    Column("secondary_color", String(9), server_default=text("'#0EA5E9'")),
    Column("favicon", String(255), server_default=text("''")),
    Column("custom_domain", String(253), nullable=True, unique=True),
    Column("default_timezone", String(64), server_default=text("'UTC'")),
    Column("default_locale", String(12), server_default=text("'en'")),
    Column("week_start", SmallInteger, server_default=text("1")),
    Column("currency", String(8), server_default=text("'USD'")),
    Column("owner_id", Uuid, ForeignKey("users.id", ondelete="PROTECT"), nullable=False),
    Column("plan", String(16), server_default=text("'standard'")),
    Column("status", String(16), server_default=text("'active'")),
    Column("onboarding_completed", Boolean, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
)

memberships = Table(
    "memberships", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(64), server_default=text("'member'")),
    Column("status", String(16), server_default=text("'active'")),
    Column("joined_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

teams = Table(
    "teams", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("name", String(160), nullable=False),
    Column("slug", String(80), nullable=False),
    Column("description", Text, server_default=text("''")),
    Column("color", String(9), server_default=text("'#0EA5E9'")),
    Column("manager_id", Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    Column("round_robin_config", JSONB, server_default=text("'{}'::jsonb")),
    Column("status", String(16), server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
)

team_memberships = Table(
    "team_memberships", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("team_id", Uuid, ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(16), server_default=text("'member'")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

# --- scheduling ------------------------------------------------------------------

event_types = Table(
    "event_types", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("owner_user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
    Column("team_id", Uuid, ForeignKey("teams.id", ondelete="CASCADE"), nullable=True),
    Column("name", String(160), nullable=False),
    Column("slug", String(80), nullable=False),
    Column("description", Text, server_default=text("''")),
    Column("duration_minutes", Integer, nullable=False),
    Column("duration_options", JSONB, server_default=text("'[]'::jsonb")),
    Column("location_type", String(16), server_default=text("'video'"), default="video"),
    Column("location_value", String(500), server_default=text("''"), default=""),
    Column("color", String(9), server_default=text("'#4F46E5'")),
    Column("visibility", String(12), server_default=text("'public'")),
    Column("questions", JSONB, server_default=text("'[]'::jsonb")),
    Column("confirmation_message", Text, server_default=text("''")),
    Column("redirect_url", String(500), server_default=text("''")),
    Column("reminders", JSONB, server_default=text("'[]'::jsonb")),
    Column("buffer_before_minutes", Integer, server_default=text("0")),
    Column("buffer_after_minutes", Integer, server_default=text("0")),
    Column("minimum_notice_minutes", Integer, server_default=text("60")),
    Column("booking_horizon_days", Integer, server_default=text("60")),
    Column("capacity", Integer, server_default=text("1")),
    Column("requires_approval", Boolean, server_default=text("false")),
    Column("requires_payment", Boolean, server_default=text("false")),
    Column("mode", String(16), server_default=text("'single'")),
    Column("video_provider", String(16), server_default=text("'none'")),
    Column("price_cents", Integer, server_default=text("0")),
    Column("currency", String(8), server_default=text("'USD'")),
    Column("payment_provider", String(12), server_default=text("'none'")),
    Column("cancellation_policy", JSONB, server_default=text("'[]'::jsonb")),
    Column("is_managed_template", Boolean, server_default=text("false")),
    Column("status", String(16), server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
)

event_type_resources = Table(
    "event_type_resources", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("event_type_id", Uuid, ForeignKey("event_types.id", ondelete="CASCADE"), nullable=False),
    Column("resource_id", Uuid, ForeignKey("resources.id", ondelete="CASCADE"), nullable=False),
)

availability_schedules = Table(
    "availability_schedules", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True),
    Column("name", String(120), server_default=text("'Working hours'")),
    Column("timezone", String(64), server_default=text("'UTC'")),
    Column("is_default", Boolean, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

availability_rules = Table(
    "availability_rules", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("schedule_id", Uuid, ForeignKey("availability_schedules.id", ondelete="CASCADE"), nullable=False),
    Column("day_of_week", SmallInteger, nullable=False),
    Column("start_time", Time, nullable=False),   # "HH:MM"
    Column("end_time", Time, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

availability_overrides = Table(
    "availability_overrides", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("schedule_id", Uuid, ForeignKey("availability_schedules.id", ondelete="CASCADE"), nullable=False),
    Column("date", Date, nullable=False),         # "YYYY-MM-DD" (DateField)
    Column("start_time", Time, nullable=True),
    Column("end_time", Time, nullable=True),
    Column("is_unavailable", Boolean, server_default=text("false")),
    Column("reason", String(255), server_default=text("''")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

blocked_dates = Table(
    "blocked_dates", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("start_at", DateTime(timezone=True), nullable=False),
    Column("end_at", DateTime(timezone=True), nullable=False),
    Column("reason", String(255), server_default=text("''")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

# Busy windows mirrored from external calendars (Google/Outlook/CalDAV) by the
# backend sync tasks. The availability service treats them like blocked dates
# so external meetings immediately prevent double-bookings.
external_busy_blocks = Table(
    "external_busy_blocks", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("account_id", Uuid, nullable=True),
    Column("external_calendar_id", String(500), server_default=text("''")),
    Column("external_event_uid", String(500), server_default=text("''")),
    Column("starts_at", DateTime(timezone=True), nullable=False),
    Column("ends_at", DateTime(timezone=True), nullable=False),
    Column("title", String(500), server_default=text("''")),
    Column("source", String(16), server_default=text("'google'")),
    Column("updated_at", DateTime(timezone=True), server_default=func.now()),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

resources = Table(
    "resources", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("name", String(160), nullable=False),
    Column("type", String(16), server_default=text("'room'")),
    Column("description", Text, server_default=text("''")),
    Column("capacity", Integer, server_default=text("1")),
    Column("timezone", String(64), server_default=text("'UTC'")),
    Column("status", String(16), server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
)

bookings = Table(
    "bookings", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("event_type_id", Uuid, ForeignKey("event_types.id", ondelete="PROTECT"), nullable=False),
    Column("host_user_id", Uuid, ForeignKey("users.id", ondelete="PROTECT"), nullable=False),
    Column("team_id", Uuid, ForeignKey("teams.id", ondelete="SET NULL"), nullable=True),
    Column("series_id", Uuid, ForeignKey("booking_series.id", ondelete="SET NULL"), nullable=True),
    Column("starts_at", DateTime(timezone=True), nullable=False),
    Column("ends_at", DateTime(timezone=True), nullable=False),
    Column("time_range", TSTZRANGE, nullable=True),
    Column("exclusive_slot", Boolean, server_default=text("true"), default=True),
    Column("duration_minutes", Integer, server_default=text("30"), default=30),
    Column("status", String(24), server_default=text("'confirmed'"), nullable=False),
    Column("location_type", String(16), server_default=text("'video'"), default="video"),
    Column("location_value", String(500), server_default=text("''"), default=""),
    Column("attendee_name", String(120), nullable=False),
    Column("attendee_email", String(254), nullable=False),
    Column("attendee_phone", String(32), server_default=text("''"), default=""),
    Column("attendee_timezone", String(64), server_default=text("'UTC'"), default="UTC"),
    Column("answers", JSONB, server_default=text("'{}'::jsonb"), default=dict),
    Column("internal_notes", Text, server_default=text("''"), default=""),
    Column("management_token_hash", String(64), server_default=text("''"), default=""),
    Column("idempotency_key", String(100), nullable=True),
    Column("hold_expires_at", DateTime(timezone=True), nullable=True),
    Column("payment_id", Uuid, nullable=True),
    Column("waitlist_entry_id", Uuid, nullable=True),
    Column("reminder_offsets_sent", JSONB, server_default=text("'[]'::jsonb"), default=list),
    Column("cancellation_reason", Text, server_default=text("''"), default=""),
    Column("cancelled_at", DateTime(timezone=True), nullable=True),
    Column("cancelled_by_id", Uuid, nullable=True),
    Column("approved_at", DateTime(timezone=True), nullable=True),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    Column("no_show_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

booking_participants = Table(
    "booking_participants", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("booking_id", Uuid, ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("role", String(16), server_default=text("'participant'"), default="participant"),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

booking_resources = Table(
    "booking_resources", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("booking_id", Uuid, ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
    Column("resource_id", Uuid, ForeignKey("resources.id", ondelete="PROTECT"), nullable=False),
    Column("time_range", TSTZRANGE, nullable=True),
    Column("is_active", Boolean, server_default=text("true")),
    Column("exclusive_slot", Boolean, server_default=text("true"), default=True),
)

booking_events = Table(
    "booking_events", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("booking_id", Uuid, ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False),
    Column("event_type", String(32), nullable=False),
    Column("actor_user_id", Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    Column("metadata", JSONB, server_default=text("'{}'::jsonb")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

waitlist_entries = Table(
    "waitlist_entries", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("event_type_id", Uuid, ForeignKey("event_types.id", ondelete="CASCADE"), nullable=False),
    Column("host_user_id", Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    Column("attendee_name", String(120), nullable=False),
    Column("attendee_email", String(254), nullable=False),
    Column("attendee_phone", String(32), server_default=text("''"), default=""),
    Column("desired_range_start", DateTime(timezone=True), nullable=True),
    Column("desired_range_end", DateTime(timezone=True), nullable=True),
    Column("priority", Integer, server_default=text("0"), default=0),
    Column("status", String(16), server_default=text("'waiting'"), default="waiting"),
    Column("promoted_booking_id", Uuid, nullable=True),
    Column("promoted_expires_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

booking_series = Table(
    "booking_series", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("event_type_id", Uuid, ForeignKey("event_types.id", ondelete="PROTECT"), nullable=False),
    Column("host_user_id", Uuid, ForeignKey("users.id", ondelete="PROTECT"), nullable=False),
    Column("rrule", String(255), nullable=False),
    Column("duration_minutes", Integer, server_default=text("30"), default=30),
    Column("starts_at", DateTime(timezone=True), nullable=False),
    Column("timezone", String(64), server_default=text("'UTC'")),
    Column("attendee_name", String(120), nullable=False),
    Column("attendee_email", String(254), nullable=False),
    Column("status", String(16), server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

routing_forms = Table(
    "routing_forms", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("name", String(160), nullable=False),
    Column("slug", String(80), nullable=False),
    Column("questions", JSONB, server_default=text("'[]'::jsonb")),
    Column("rules", JSONB, server_default=text("'[]'::jsonb")),
    Column("default_event_type_id", Uuid, nullable=True),
    Column("is_active", Boolean, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
)

# --- platform ----------------------------------------------------------------------

audit_logs = Table(
    "audit_logs", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("org_id", Uuid, nullable=True),
    Column("actor_user_id", Uuid, nullable=True),
    Column("action", String(64), nullable=False),
    Column("target_type", String(64), server_default=text("''")),
    Column("target_id", String(64), server_default=text("''")),
    Column("metadata", JSONB, server_default=text("'{}'::jsonb")),
    Column("ip", String(45), nullable=True),
    Column("user_agent", String(400), server_default=text("''")),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

notifications = Table(
    "notifications", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("type", String(32), server_default=text("'system'")),
    Column("title", String(200), nullable=False),
    Column("body", Text, server_default=text("''")),
    Column("payload", JSONB, server_default=text("'{}'::jsonb")),
    Column("read_at", DateTime(timezone=True), nullable=True),
    Column("sent_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

webhooks = Table(
    "webhooks", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("url", String(500), nullable=False),
    Column("secret_hash", String(64), nullable=False),
    Column("events", JSONB, server_default=text("'[]'::jsonb")),
    Column("is_active", Boolean, server_default=text("true")),
    Column("created_by_id", Uuid, nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

webhook_deliveries = Table(
    "webhook_deliveries", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("webhook_id", Uuid, ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False),
    Column("event_type", String(64), nullable=False),
    Column("payload", JSONB, server_default=text("'{}'::jsonb")),
    Column("response_status", Integer, nullable=True),
    Column("response_body", Text, server_default=text("''")),
    Column("attempts", Integer, server_default=text("0")),
    Column("next_retry_at", DateTime(timezone=True), nullable=True),
    Column("delivered_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

api_keys = Table(
    "api_keys", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("name", String(120), nullable=False),
    Column("key_prefix", String(16), nullable=False, unique=True),
    Column("key_hash", String(64), nullable=False, unique=True),
    Column("scopes", JSONB, server_default=text("'[]'::jsonb")),
    Column("created_by_id", Uuid, nullable=True),
    Column("last_used_at", DateTime(timezone=True), nullable=True),
    Column("expires_at", DateTime(timezone=True), nullable=True),
    Column("revoked_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

# Mirror of backend apps/devplatform JwtSigningKey (feature 20): JWT signing
# keys with kid rotation. Django owns migrations + issuance; the engine only
# READS rows to resolve a token's kid to its signing secret. Private halves
# are Fernet-encrypted at rest (aether_shared.runtime_config ring).
dev_jwt_keys = Table(
    "dev_jwt_keys", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("kid", String(32), nullable=False, unique=True),
    Column("algorithm", String(10), server_default=text("'HS256'")),
    Column("public_jwk", JSONB, server_default=text("'{}'::jsonb")),
    Column("private_enc", LargeBinary, nullable=True),
    Column("status", String(12), server_default=text("'active'")),
    Column("activated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("retired_at", DateTime(timezone=True), nullable=True),
)

feature_flags = Table(
    "feature_flags", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("key", String(64), nullable=False, unique=True),
    Column("description", String(255), server_default=text("''")),
    Column("is_enabled_globally", Boolean, server_default=text("false")),
    Column("enabled_org_ids", JSONB, server_default=text("'[]'::jsonb")),
    Column("enabled_user_ids", JSONB, server_default=text("'[]'::jsonb")),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

system_settings = Table(
    "system_settings", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("key", String(64), nullable=False, unique=True),
    Column("value", JSONB, nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

analytics_events = Table(
    "analytics_events", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("org_id", Uuid, nullable=True),
    Column("user_id", Uuid, nullable=True),
    Column("event_type", String(64), nullable=False),
    Column("properties", JSONB, server_default=text("'{}'::jsonb"), default=dict),
    Column("ip", String(45), nullable=True),
    Column("user_agent", String(400), server_default=text("''"), default=""),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

payment_records = Table(
    "payment_records", metadata,
    Column("id", Uuid, primary_key=True, default=uuid.uuid4),
    Column("org_id", Uuid, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
    Column("user_id", Uuid, nullable=True),
    Column("amount_cents", Integer, nullable=False),
    Column("currency", String(8), server_default=text("'USD'")),
    Column("status", String(16), server_default=text("'pending'")),
    Column("provider", String(32), server_default=text("'manual'")),
    Column("provider_reference", String(255), server_default=text("''")),
    Column("refunded_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
)

outbox_events = Table(
    "outbox_events", metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("event_type", String(64), nullable=False),
    Column("payload", JSONB, server_default=text("'{}'::jsonb"), default=dict),
    Column("status", String(16), server_default=text("'pending'"), default="pending"),
    Column("attempts", Integer, server_default=text("0"), default=0),
    Column("last_error", Text, server_default=text("''"), default=""),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), default=_utcnow),
    Column("processed_at", DateTime(timezone=True), nullable=True),
)
