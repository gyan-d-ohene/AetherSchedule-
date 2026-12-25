"""Lead Scout — hardened Django admin registrations (platform staff)."""
from __future__ import annotations

from django.contrib import admin

from apps.lead_scout.models import ScoutRun, ScoutSignal, ScoutSource


@admin.register(ScoutSource)
class ScoutSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "kind", "enabled", "cadence_minutes", "last_run_at",
                    "total_leads_found")
    list_filter = ("kind", "enabled")
    search_fields = ("name", "query")
    readonly_fields = ("last_run_at", "total_leads_found", "created_at", "updated_at")


@admin.register(ScoutSignal)
class ScoutSignalAdmin(admin.ModelAdmin):
    list_display = ("kind", "company", "domain", "status", "lead", "created_at")
    list_filter = ("kind", "status")
    search_fields = ("company", "domain", "contact_email")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ScoutRun)
class ScoutRunAdmin(admin.ModelAdmin):
    list_display = ("id", "source", "trigger", "status", "candidates_found",
                    "leads_created", "qualified", "started_at")
    list_filter = ("status", "trigger")
    readonly_fields = ("stage_log", "error", "started_at", "finished_at",
                       "candidates_found", "leads_created", "leads_updated", "qualified")
