"""Django admin registration for the operator-console app (4.1 — previously
the four AI-console models had no admin exposure). All four are mutable only
through the console APIs; admin provides inspection."""
from django.contrib import admin

from apps.control.models import ControlAiAction, ControlAiMessage, ControlAiThread, ControlSavedReport


@admin.register(ControlSavedReport)
class ControlSavedReportAdmin(admin.ModelAdmin):
    list_display = ("name", "report_type", "range_days", "format", "created_by", "last_run_at", "last_row_count")
    search_fields = ("name", "report_type")


@admin.register(ControlAiThread)
class ControlAiThreadAdmin(admin.ModelAdmin):
    list_display = ("title", "created_by", "created_at", "updated_at")
    search_fields = ("title",)


@admin.register(ControlAiMessage)
class ControlAiMessageAdmin(admin.ModelAdmin):
    list_display = ("thread", "role", "tool_name", "created_at")
    list_filter = ("role",)


@admin.register(ControlAiAction)
class ControlAiActionAdmin(admin.ModelAdmin):
    list_display = ("kind", "risk", "status", "proposed_by", "decided_by", "created_at", "executed_at")
    list_filter = ("status", "kind")
