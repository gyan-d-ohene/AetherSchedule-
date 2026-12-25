"""Growth Engine admin — platform operators inspect (never edit) the
autonomy layer. Switches belong to the business owner; operators can flip
them from here as support."""
from __future__ import annotations

from django.contrib import admin

from apps.growth.models import (CompetitorWatch, DailyTopic, GrowthSettings, OutcomeEvent,
                                OutcomeLink, OutcomeSnapshot, PredictiveSlot, ProfileAudit,
                                RadarDigest)


@admin.register(GrowthSettings)
class GrowthSettingsAdmin(admin.ModelAdmin):
    list_display = ("org", "auto_topics", "auto_publish", "auto_audits", "radar_enabled",
                    "predictive_enabled", "topic_hour_utc")
    list_filter = ("auto_topics", "auto_publish", "auto_audits", "radar_enabled")
    search_fields = ("org__slug", "org__name")
    readonly_fields = ("last_topic_date", "last_audit_at", "last_radar_at", "created_at", "updated_at")


@admin.register(DailyTopic)
class DailyTopicAdmin(admin.ModelAdmin):
    list_display = ("org", "for_date", "slot", "title", "platform", "status", "published_at")
    list_filter = ("status", "platform", "source")
    search_fields = ("title", "org__slug")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ProfileAudit)
class ProfileAuditAdmin(admin.ModelAdmin):
    list_display = ("org", "kind", "score", "previous_score", "status", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("org__slug",)
    readonly_fields = ("strengths", "issues", "recommendations", "summary", "model",
                       "created_at", "updated_at")


@admin.register(CompetitorWatch)
class CompetitorWatchAdmin(admin.ModelAdmin):
    list_display = ("org", "name", "platform", "vanity_name", "active")
    list_filter = ("platform", "active")
    search_fields = ("org__slug", "name")


@admin.register(RadarDigest)
class RadarDigestAdmin(admin.ModelAdmin):
    list_display = ("org", "for_date")
    readonly_fields = ("cadence", "gaps", "narrative", "model", "created_at", "updated_at")


@admin.register(PredictiveSlot)
class PredictiveSlotAdmin(admin.ModelAdmin):
    list_display = ("org", "content_type", "day_of_week", "hour", "score", "sample")
    list_filter = ("content_type",)


class OutcomeEventInline(admin.TabularInline):
    model = OutcomeEvent
    extra = 0
    readonly_fields = ("kind", "ref", "amount_minor", "occurred_at")


@admin.register(OutcomeLink)
class OutcomeLinkAdmin(admin.ModelAdmin):
    list_display = ("token", "org", "label", "clicks", "leads", "conversions", "revenue_minor")
    search_fields = ("token", "org__slug", "label")
    inlines = [OutcomeEventInline]
    readonly_fields = ("created_at", "updated_at")


@admin.register(OutcomeEvent)
class OutcomeEventAdmin(admin.ModelAdmin):
    list_display = ("kind", "link", "ref", "amount_minor", "occurred_at")
    list_filter = ("kind",)


@admin.register(OutcomeSnapshot)
class OutcomeSnapshotAdmin(admin.ModelAdmin):
    list_display = ("org", "period_start", "period_end", "clicks", "leads",
                    "conversions", "revenue_minor")
    readonly_fields = ("narrative", "model", "created_at", "updated_at")
