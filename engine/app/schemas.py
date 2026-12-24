"""Pydantic request schemas for the engine.

Boundary validation notes:
* AttendeeIn.timezone is checked against the IANA database (tz_truth) — an
  invalid zone is a 422 before any row is built (ZoneInfo would raise deep in
  the services otherwise).
* email-validator backs EmailStr (declared in engine/requirements.txt).
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator

from aether_shared.tz_truth import is_valid_zone


class AttendeeIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=32)
    timezone: str = Field(default="UTC", max_length=64)

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        if not is_valid_zone(value):
            raise ValueError("timezone must be a valid IANA zone name (e.g. Europe/Berlin)")
        return value


class HoldIn(BaseModel):
    event_type_id: str
    start: datetime
    duration_minutes: int | None = None
    attendee: AttendeeIn | None = None
    mode: str | None = None
    host_user_id: str | None = None
    # ALTCHA proof-of-work human check (same widget/field as booking creation)
    altcha: str | None = Field(default=None, max_length=8000)


class BookingIn(BaseModel):
    event_type_id: str
    start: datetime
    duration_minutes: int | None = None
    attendee: AttendeeIn
    answers: dict = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=100)
    hold_id: str | None = None
    mode: str | None = None
    host_user_id: str | None = None
    # ALTCHA proof-of-work human check (base64 JSON from the <altcha-widget> / widget.js)
    altcha: str | None = Field(default=None, max_length=8000)


class RescheduleIn(BaseModel):
    new_start: datetime
    duration_minutes: int | None = None
    reason: str | None = None


class CancelIn(BaseModel):
    reason: str | None = None


class WaitlistIn(BaseModel):
    """Public waitlist join. NOTE: there is deliberately no client-supplied
    priority — queue position is server-computed FIFO (join timestamp)."""
    event_type_id: str
    attendee_name: str = Field(min_length=1, max_length=120)
    attendee_email: EmailStr
    attendee_phone: str | None = None
    desired_range_start: datetime | None = None
    desired_range_end: datetime | None = None
    # ALTCHA proof-of-work human check
    altcha: str | None = Field(default=None, max_length=8000)


class RecommendationIn(BaseModel):
    host_user_id: str
    participants: list[str] = Field(default_factory=list)
    from_time: datetime = Field(alias="from")
    to_time: datetime = Field(alias="to")
    duration_minutes: int = 30
    event_type_id: str | None = None
    attendee_tzs: list[str] | None = None
    density_ceiling: int = Field(default=6, ge=1, le=20)
    series_index: int | None = None
    limit: int = Field(default=25, ge=1, le=200)
    # "default" utility ranking | "focus" = Batch-My-Meetings guardrails
    mode: str = Field(default="default", pattern="^(default|focus)$")
    max_meeting_hours_per_day: float | None = Field(default=None, ge=0, le=24)
    max_consecutive_calls: int | None = Field(default=None, ge=1, le=12)

    model_config = {"populate_by_name": True}

    @field_validator("attendee_tzs")
    @classmethod
    def _validate_tzs(cls, value: list[str] | None) -> list[str] | None:
        if value and not all(is_valid_zone(tz) for tz in value):
            raise ValueError("attendee_tzs must all be valid IANA zone names")
        return value


class SolverMeetingIn(BaseModel):
    id: str
    duration_minutes: int = Field(ge=5, le=600)
    participants: list[str] = Field(default_factory=list)
    in_person: bool = False
    not_before: datetime | None = None
    not_after: datetime | None = None


class SolverIn(BaseModel):
    host_user_id: str
    meetings: list[SolverMeetingIn] = Field(min_length=1, max_length=20)
    from_time: datetime = Field(alias="from")
    to_time: datetime = Field(alias="to")
    dependencies: list[dict] = Field(default_factory=list)
    density_ceiling: int = Field(default=6, ge=1, le=20)
    travel_minutes: int = Field(default=30, ge=0, le=240)
    timezone: str | None = None

    model_config = {"populate_by_name": True}

    @field_validator("timezone")
    @classmethod
    def _validate_timezone(cls, value: str | None) -> str | None:
        if value is not None and not is_valid_zone(value):
            raise ValueError("timezone must be a valid IANA zone name")
        return value


class WaitlistClaimIn(BaseModel):
    """Claim of a promoted waitlist offer. `offer_token` is the HMAC-signed
    offer (entry_id + slot_start + ~15 min expiry) delivered with the
    promotion; ALTCHA proves a human is claiming."""
    offer_token: str = Field(min_length=16, max_length=4096)
    slot_start: datetime
    duration_minutes: int | None = None
    idempotency_key: str | None = Field(default=None, max_length=100)
    altcha: str | None = Field(default=None, max_length=8000)
