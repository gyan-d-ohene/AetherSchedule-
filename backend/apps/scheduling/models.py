"""Event types, availability, resources, bookings, waitlist, series, routing.

DOUBLE-BOOKING PREVENTION (authoritative, database layer):
  * bookings_host_no_overlap  — EXCLUDE USING gist (host_user_id =, time_range &&)
                                WHERE status IN (hold, pending_approval, confirmed)
                                AND exclusive_slot
  * booking_resources_no_overlap — EXCLUDE USING gist (resource_id =, time_range &&)
                                WHERE is_active AND exclusive_slot

``exclusive_slot`` is the capacity-aware flag: capacity-1 bookings reserve an
exclusive host/resource window (hard DB guarantee). Group bookings (capacity>1)
share a slot, so multiple attendee rows intentionally overlap; their capacity
is enforced transactionally under a Redis lock + a CHECK-style count guard in
the booking service, and resource reservations for group slots collapse to the
first attendee's row.
"""
from __future__ import annotations

import uuid

from core.pg_compat import ExclusionConstraint
from core.pg_compat import DateTimeRangeField
from django.contrib.postgres.fields import RangeOperators
from core.pg_compat import GinIndex, GistIndex
from django.db import models

from aether_shared.enums import (
    ACTIVE_BOOKING_STATUSES, BOOKING_STATUSES, CANCELLATION_FEE_KINDS, EVENT_MODES,
    EVENT_STATUSES, EVENT_VISIBILITY, LOCATION_TYPES, QUESTION_TYPES,
    RESOURCE_TYPES, VIDEO_PROVIDERS, WAITLIST_STATUSES,
)
from aether_shared.utils import utcnow

from django.conf import settings


class EventType(models.Model):
    DURATIONS_HELP = "duration_options: [15, 30, 45, 60] — multiple duration choices for one event type."

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="event_types")
    owner_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name="owned_event_types")
    team = models.ForeignKey("orgs.Team", null=True, blank=True, on_delete=models.CASCADE, related_name="event_types")

    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=80)
    description = models.TextField(blank=True, default="")
    duration_minutes = models.PositiveIntegerField(default=30)
    duration_options = models.JSONField(default=list, blank=True)          # [15,30,45,60]
    location_type = models.CharField(max_length=16, choices=[(v, v) for v in LOCATION_TYPES], default="video")
    location_value = models.CharField(max_length=500, blank=True, default="")  # user-provided URL/room/phone — no external API
    color = models.CharField(max_length=9, default="#4F46E5")
    visibility = models.CharField(max_length=12, choices=[(v, v) for v in EVENT_VISIBILITY], default="public")

    questions = models.JSONField(default=list, blank=True)                 # document-shaped, schema-validated
    confirmation_message = models.TextField(blank=True, default="")
    redirect_url = models.CharField(max_length=500, blank=True, default="")
    reminders = models.JSONField(default=list, blank=True)                 # [{offset_minutes, channels}]
    required_resources = models.ManyToManyField("Resource", through="EventTypeResource", related_name="event_types", blank=True)

    # --- scheduling mode + integrations (2.1) ---------------------------------
    mode = models.CharField(max_length=16, choices=[(v, v) for v in EVENT_MODES], default="single")
    # single: one host; round_robin: fairness pool; collective: ALL hosts required
    video_provider = models.CharField(max_length=16, choices=[(v, v) for v in VIDEO_PROVIDERS], default="none")
    # none -> location_value used as-is; google_meet / ms_teams / zoom auto-provisioned
    price_cents = models.PositiveIntegerField(default=0)
    currency = models.CharField(max_length=8, default="USD")
    payment_provider = models.CharField(max_length=12, choices=[(v, v) for v in ("none", "paystack")], default="none")
    # sliding-scale cancellation / no-show fees: [{"from_minutes_before": 1440,
    #   "kind": "none"|"percent"|"fixed", "value": 0}] evaluated top-down
    cancellation_policy = models.JSONField(default=list, blank=True)
    # managed org templates: locked configuration pushed to member copies
    is_managed_template = models.BooleanField(default=False)
    managed_from = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="template_instances")

    buffer_before_minutes = models.PositiveIntegerField(default=0)
    buffer_after_minutes = models.PositiveIntegerField(default=0)
    minimum_notice_minutes = models.PositiveIntegerField(default=60)
    booking_horizon_days = models.PositiveIntegerField(default=60)
    capacity = models.PositiveIntegerField(default=1)
    requires_approval = models.BooleanField(default=False)
    requires_payment = models.BooleanField(default=False)

    status = models.CharField(max_length=16, choices=[(v, v) for v in EVENT_STATUSES], default="active")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "event_types"
        constraints = [
            models.UniqueConstraint(fields=["owner_user", "slug"], condition=models.Q(team__isnull=True, deleted_at__isnull=True), name="event_type_user_slug_unique"),
            models.UniqueConstraint(fields=["team", "slug"], condition=models.Q(team__isnull=False, deleted_at__isnull=True), name="event_type_team_slug_unique"),
            models.CheckConstraint(check=models.Q(duration_minutes__gt=0), name="event_type_duration_positive"),
            models.CheckConstraint(check=models.Q(capacity__gte=1), name="event_type_capacity_min_1"),
            models.CheckConstraint(check=models.Q(mode__in=EVENT_MODES), name="event_type_mode_valid"),
        ]
        indexes = [
            models.Index(fields=["org", "status"], name="event_types_org_status_idx"),
            models.Index(fields=["slug"], name="event_types_slug_idx"),
            GinIndex(fields=["questions"], name="event_types_questions_gin"),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"

    @property
    def effective_durations(self) -> list[int]:
        return sorted({int(d) for d in (self.duration_options or [])} | {int(self.duration_minutes)})


class EventTypeResource(models.Model):
    """Resources an event type requires (all must be available at booking time)."""

    id = models.BigAutoField(primary_key=True)
    event_type = models.ForeignKey(EventType, on_delete=models.CASCADE)
    resource = models.ForeignKey("Resource", on_delete=models.CASCADE)

    class Meta:
        db_table = "event_type_resources"
        constraints = [models.UniqueConstraint(fields=["event_type", "resource"], name="event_type_resource_unique")]


class AvailabilitySchedule(models.Model):
    """Named schedule per user; working hours interpreted in schedule.timezone."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="availability_schedules")
    org = models.ForeignKey("orgs.Organization", null=True, blank=True, on_delete=models.CASCADE, related_name="availability_schedules")
    name = models.CharField(max_length=120, default="Working hours")
    timezone = models.CharField(max_length=64, default="UTC")
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "availability_schedules"
        constraints = [
            models.UniqueConstraint(fields=["user"], condition=models.Q(is_default=True), name="one_default_schedule_per_user"),
        ]


class AvailabilityRule(models.Model):
    """Recurring weekly working hours. day_of_week: 0=Monday .. 6=Sunday (ISO)."""

    id = models.BigAutoField(primary_key=True)
    schedule = models.ForeignKey(AvailabilitySchedule, on_delete=models.CASCADE, related_name="rules")
    day_of_week = models.SmallIntegerField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "availability_rules"
        constraints = [models.CheckConstraint(check=models.Q(day_of_week__gte=0, day_of_week__lte=6), name="availability_dow_range")]
        indexes = [models.Index(fields=["schedule", "day_of_week"], name="avail_rules_sched_dow_idx")]


class AvailabilityOverride(models.Model):
    """Date-specific override: open extra hours (start/end set, is_unavailable=False)
    or close (is_unavailable=True) for a whole day."""

    id = models.BigAutoField(primary_key=True)
    schedule = models.ForeignKey(AvailabilitySchedule, on_delete=models.CASCADE, related_name="overrides")
    date = models.DateField(db_index=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    is_unavailable = models.BooleanField(default=False)
    reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "availability_overrides"
        indexes = [models.Index(fields=["schedule", "date"], name="avail_overrides_sched_date_idx")]


class BlockedDate(models.Model):
    """User-level blocks: full-day, multi-day or time-range; doubles as out-of-office."""

    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="blocked_dates")
    start_at = models.DateTimeField()
    end_at = models.DateTimeField()
    reason = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "blocked_dates"
        constraints = [models.CheckConstraint(check=models.Q(end_at__gt=models.F("start_at")), name="blocked_dates_valid_range")]
        indexes = [models.Index(fields=["user", "start_at", "end_at"], name="blocked_dates_user_range_idx")]


class Resource(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="resources")
    name = models.CharField(max_length=160)
    type = models.CharField(max_length=16, choices=[(v, v) for v in RESOURCE_TYPES], default="room")
    description = models.TextField(blank=True, default="")
    capacity = models.PositiveIntegerField(default=1)
    timezone = models.CharField(max_length=64, default="UTC")
    status = models.CharField(max_length=16, default="active")  # active | disabled
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "resources"
        indexes = [models.Index(fields=["org", "status"], name="resources_org_status_idx")]


class ResourceAvailabilityRule(models.Model):
    id = models.BigAutoField(primary_key=True)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name="rules")
    day_of_week = models.SmallIntegerField()
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        db_table = "resource_availability_rules"


class ResourceAvailabilityOverride(models.Model):
    id = models.BigAutoField(primary_key=True)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name="overrides")
    date = models.DateField(db_index=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    is_unavailable = models.BooleanField(default=False)

    class Meta:
        db_table = "resource_availability_overrides"


class Booking(models.Model):
    """Booking record of record. time_range is the GIST-indexed tstzrange."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="bookings")
    event_type = models.ForeignKey(EventType, on_delete=models.PROTECT, related_name="bookings")
    host_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="hosted_bookings")
    team = models.ForeignKey("orgs.Team", null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")
    series = models.ForeignKey("BookingSeries", null=True, blank=True, on_delete=models.SET_NULL, related_name="instances")

    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    time_range = DateTimeRangeField(null=True, blank=True, db_column="time_range")
    exclusive_slot = models.BooleanField(default=True)   # capacity-aware: False for group bookings
    duration_minutes = models.PositiveIntegerField(default=30)

    status = models.CharField(max_length=24, choices=[(v, v) for v in BOOKING_STATUSES], default="confirmed", db_index=True)
    location_type = models.CharField(max_length=16, choices=[(v, v) for v in LOCATION_TYPES], default="video")
    location_value = models.CharField(max_length=500, blank=True, default="")

    attendee_name = models.CharField(max_length=120)
    attendee_email = models.EmailField(db_index=True)
    attendee_phone = models.CharField(max_length=32, blank=True, default="")
    attendee_timezone = models.CharField(max_length=64, default="UTC")
    answers = models.JSONField(default=dict, blank=True)

    internal_notes = models.TextField(blank=True, default="")
    management_token_hash = models.CharField(max_length=64, blank=True, default="")
    # external calendar mirror (two-way sync write-back target)
    mirror_account = models.ForeignKey("platform.ConnectedAccount", null=True, blank=True, on_delete=models.SET_NULL, related_name="mirrored_bookings")
    mirror_event_id = models.CharField(max_length=255, blank=True, default="")
    idempotency_key = models.CharField(max_length=100, null=True, blank=True)
    hold_expires_at = models.DateTimeField(null=True, blank=True)
    payment = models.ForeignKey("platform.PaymentRecord", null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")
    waitlist_entry = models.ForeignKey("WaitlistEntry", null=True, blank=True, on_delete=models.SET_NULL, related_name="bookings")
    reminder_offsets_sent = models.JSONField(default=list, blank=True)

    cancellation_reason = models.TextField(blank=True, default="")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    no_show_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "bookings"
        constraints = [
            ExclusionConstraint(
                name="bookings_host_no_overlap",
                index_type="gist",
                expressions=[
                    ("host_user_id", RangeOperators.EQUAL),
                    ("time_range", RangeOperators.OVERLAPS),
                ],
                condition=models.Q(status__in=ACTIVE_BOOKING_STATUSES, exclusive_slot=True, time_range__isnull=False),
            ),
            models.UniqueConstraint(fields=["idempotency_key"], condition=models.Q(idempotency_key__isnull=False), name="bookings_idempotency_unique"),
            models.CheckConstraint(check=models.Q(ends_at__gt=models.F("starts_at")), name="bookings_valid_time_range"),
            models.CheckConstraint(check=models.Q(status__in=BOOKING_STATUSES), name="bookings_status_valid"),
        ]
        indexes = [
            models.Index(fields=["org", "starts_at"], name="bookings_org_starts_idx"),
            models.Index(fields=["host_user", "starts_at"], name="bookings_host_starts_idx"),
            models.Index(fields=["attendee_email"], name="bookings_attendee_email_idx"),
            models.Index(fields=["status"], name="bookings_status_idx"),
            GinIndex(fields=["answers"], name="bookings_answers_gin"),
        ]

    def save(self, *args, **kwargs):
        if self.starts_at and self.ends_at:
            from psycopg.types.range import Range

            self.time_range = Range(self.starts_at, self.ends_at, bounds="[)")
        super().save(*args, **kwargs)


class BookingParticipant(models.Model):
    ROLES = (("host", "host"), ("organizer", "organizer"), ("participant", "participant"))

    id = models.BigAutoField(primary_key=True)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="participants")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="booking_participations")
    role = models.CharField(max_length=16, choices=ROLES, default="participant")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "booking_participants"
        constraints = [models.UniqueConstraint(fields=["booking", "user"], name="booking_participants_unique")]


class BookingResource(models.Model):
    """Resource reservation per booking. Group bookings collapse to one row per
    (resource, slot) — the first attendee reserves; capacity holds the rest."""

    id = models.BigAutoField(primary_key=True)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="resource_reservations")
    resource = models.ForeignKey(Resource, on_delete=models.PROTECT, related_name="reservations")
    time_range = DateTimeRangeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    exclusive_slot = models.BooleanField(default=True)

    class Meta:
        db_table = "booking_resources"
        constraints = [
            ExclusionConstraint(
                name="booking_resources_no_overlap",
                index_type="gist",
                expressions=[
                    ("resource_id", RangeOperators.EQUAL),
                    ("time_range", RangeOperators.OVERLAPS),
                ],
                condition=models.Q(is_active=True, exclusive_slot=True, time_range__isnull=False),
            ),
        ]
        indexes = [GistIndex(fields=["time_range"], name="booking_resources_range_gist")]


class BookingEvent(models.Model):
    """Immutable per-booking audit trail — insert only."""

    id = models.BigAutoField(primary_key=True)
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name="events")
    event_type = models.CharField(max_length=32)
    actor_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False, db_index=True)

    class Meta:
        db_table = "booking_events"
        indexes = [models.Index(fields=["booking", "created_at"], name="booking_events_booking_idx")]


class WaitlistEntry(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="waitlist_entries")
    event_type = models.ForeignKey(EventType, on_delete=models.CASCADE, related_name="waitlist")
    host_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="waitlist_hostings")
    attendee_name = models.CharField(max_length=120)
    attendee_email = models.EmailField(db_index=True)
    attendee_phone = models.CharField(max_length=32, blank=True, default="")
    desired_range_start = models.DateTimeField(null=True, blank=True)
    desired_range_end = models.DateTimeField(null=True, blank=True)
    priority = models.IntegerField(default=0)  # higher = earlier in tier
    status = models.CharField(max_length=16, choices=[(v, v) for v in WAITLIST_STATUSES], default="waiting")
    promoted_booking = models.ForeignKey(Booking, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    promoted_expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "waitlist_entries"
        indexes = [
            models.Index(fields=["event_type", "status"], name="waitlist_et_status_idx"),
            models.Index(fields=["attendee_email"], name="waitlist_email_idx"),
        ]


class BookingSeries(models.Model):
    """Recurring series (RRULE, RFC 5545). Instances are ordinary bookings with
    series FK; per-instance overrides are plain bookings edits (exceptions)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="booking_series")
    event_type = models.ForeignKey(EventType, on_delete=models.PROTECT, related_name="series")
    host_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="series_hosting")
    rrule = models.CharField(max_length=255)            # e.g. FREQ=WEEKLY;COUNT=12
    duration_minutes = models.PositiveIntegerField(default=30)
    starts_at = models.DateTimeField()                  # first occurrence
    timezone = models.CharField(max_length=64, default="UTC")
    attendee_name = models.CharField(max_length=120)
    attendee_email = models.EmailField()
    status = models.CharField(max_length=16, default="active")  # active | cancelled
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "booking_series"
        indexes = [models.Index(fields=["org", "status"], name="booking_series_org_idx")]


class PollOption(models.Model):
    """One candidate window inside a group meeting poll."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    poll = models.ForeignKey("GroupPoll", on_delete=models.CASCADE, related_name="options")
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()

    class Meta:
        db_table = "group_poll_options"
        ordering = ["starts_at"]


class GroupPoll(models.Model):
    """Zero-friction multi-participant meeting poll (magic-link).

    3-10 external guests tap the windows they can make; when every required
    vote is in, the option with the most votes locks: a booking is created,
    the video room provisioned and invites dispatched."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="group_polls")
    event_type = models.ForeignKey(EventType, null=True, blank=True, on_delete=models.SET_NULL, related_name="group_polls")
    host_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="group_polls")
    title = models.CharField(max_length=200)
    token_hash = models.CharField(max_length=64, unique=True)   # magic-link access
    participants = models.JSONField(default=list, blank=True)   # [{name, email}]
    required_votes = models.PositiveIntegerField(default=3)
    status = models.CharField(max_length=16, default="open")    # open | booked | closed | expired
    booking = models.ForeignKey(Booking, null=True, blank=True, on_delete=models.SET_NULL, related_name="group_polls")
    timezone = models.CharField(max_length=64, default="UTC")
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "group_polls"
        indexes = [models.Index(fields=["org", "status"], name="group_polls_org_status_idx")]


class GroupPollVote(models.Model):
    id = models.BigAutoField(primary_key=True)
    poll = models.ForeignKey(GroupPoll, on_delete=models.CASCADE, related_name="votes")
    option = models.ForeignKey(PollOption, on_delete=models.CASCADE, related_name="votes")
    voter_email = models.EmailField(db_index=True)
    voter_name = models.CharField(max_length=120, blank=True, default="")
    created_at = models.DateTimeField(default=utcnow, editable=False)

    class Meta:
        db_table = "group_poll_votes"
        constraints = [models.UniqueConstraint(fields=["option", "voter_email"], name="group_poll_vote_unique")]


class RoutingForm(models.Model):
    """Deterministic rules engine: answers -> event type (meeting chains)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    org = models.ForeignKey("orgs.Organization", on_delete=models.CASCADE, related_name="routing_forms")
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=80)
    questions = models.JSONField(default=list, blank=True)
    rules = models.JSONField(default=list, blank=True)   # [{when:{qid,op,value}, then: event_type_id}]
    default_event_type = models.ForeignKey(EventType, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(default=utcnow, editable=False)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "routing_forms"
        constraints = [models.UniqueConstraint(fields=["org", "slug"], condition=models.Q(deleted_at__isnull=True), name="routing_form_slug_unique")]
        indexes = [GinIndex(fields=["questions"], name="routing_forms_questions_gin")]
