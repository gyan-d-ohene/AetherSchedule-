from django.contrib import admin

from apps.scheduling.models import (
    AvailabilityOverride,
    AvailabilityRule,
    AvailabilitySchedule,
    BlockedDate,
    Booking,
    BookingEvent,
    BookingParticipant,
    BookingResource,
    BookingSeries,
    EventType,
    Resource,
    RoutingForm,
    WaitlistEntry,
)


@admin.register(EventType)
class EventTypeAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "slug", "duration_minutes", "visibility", "status", "capacity")
    search_fields = ("name", "slug", "org__name")
    list_filter = ("visibility", "status", "requires_approval")
    readonly_fields = ("created_at", "updated_at", "deleted_at")


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display = ("id", "org", "event_type", "host_user", "attendee_email", "starts_at", "status")
    search_fields = ("attendee_email", "attendee_name", "host_user__email")
    list_filter = ("status",)
    readonly_fields = ("time_range", "answers", "created_at", "updated_at")


@admin.register(BookingEvent)
class BookingEventAdmin(admin.ModelAdmin):
    list_display = ("booking", "event_type", "actor_user", "created_at")
    search_fields = ("booking__attendee_email", "event_type")
    readonly_fields = ("metadata",)


@admin.register(BookingParticipant)
class BookingParticipantAdmin(admin.ModelAdmin):
    list_display = ("booking", "user", "role")


@admin.register(BookingResource)
class BookingResourceAdmin(admin.ModelAdmin):
    list_display = ("booking", "resource", "is_active", "exclusive_slot")
    readonly_fields = ("time_range",)


@admin.register(AvailabilitySchedule)
class AvailabilityScheduleAdmin(admin.ModelAdmin):
    list_display = ("user", "name", "timezone", "is_default")


@admin.register(AvailabilityRule)
class AvailabilityRuleAdmin(admin.ModelAdmin):
    list_display = ("schedule", "day_of_week", "start_time", "end_time")


@admin.register(AvailabilityOverride)
class AvailabilityOverrideAdmin(admin.ModelAdmin):
    list_display = ("schedule", "date", "is_unavailable", "reason")


@admin.register(BlockedDate)
class BlockedDateAdmin(admin.ModelAdmin):
    list_display = ("user", "start_at", "end_at", "reason")


@admin.register(Resource)
class ResourceAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "type", "status", "capacity")
    search_fields = ("name", "org__name")
    list_filter = ("type", "status")


@admin.register(WaitlistEntry)
class WaitlistEntryAdmin(admin.ModelAdmin):
    list_display = ("event_type", "attendee_email", "priority", "status", "promoted_expires_at")
    list_filter = ("status",)
    search_fields = ("attendee_email", "event_type__name")


@admin.register(BookingSeries)
class BookingSeriesAdmin(admin.ModelAdmin):
    list_display = ("event_type", "host_user", "rrule", "starts_at", "status")
    search_fields = ("attendee_email", "event_type__name")


@admin.register(RoutingForm)
class RoutingFormAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "slug", "is_active")
    search_fields = ("name", "org__name")


# --- 4.1: previously unregistered models -------------------------------------

from apps.scheduling.models import (  # noqa: E402
    EventTypeResource,
    GroupPoll,
    GroupPollVote,
    PollOption,
    ResourceAvailabilityOverride,
    ResourceAvailabilityRule,
)


@admin.register(EventTypeResource)
class EventTypeResourceAdmin(admin.ModelAdmin):
    list_display = ("event_type", "resource")
    search_fields = ("event_type__name", "resource__name")


@admin.register(ResourceAvailabilityRule)
class ResourceAvailabilityRuleAdmin(admin.ModelAdmin):
    list_display = ("resource", "day_of_week", "start_time", "end_time")
    list_filter = ("day_of_week",)


@admin.register(ResourceAvailabilityOverride)
class ResourceAvailabilityOverrideAdmin(admin.ModelAdmin):
    list_display = ("resource", "date", "start_time", "end_time", "is_unavailable")
    list_filter = ("is_unavailable",)


@admin.register(GroupPoll)
class GroupPollAdmin(admin.ModelAdmin):
    list_display = ("title", "org", "host_user", "required_votes", "created_at")
    search_fields = ("title", "org__name")

    def get_exclude(self, request, obj=None):
        return ("token_hash",)


@admin.register(PollOption)
class PollOptionAdmin(admin.ModelAdmin):
    list_display = ("poll", "starts_at", "ends_at")


@admin.register(GroupPollVote)
class GroupPollVoteAdmin(admin.ModelAdmin):
    list_display = ("poll", "option", "voter_email", "voter_name", "created_at")
    search_fields = ("voter_email",)
