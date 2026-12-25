"""Admin registration for the support automation suite — the unified
cross-channel inbox lives inside the hardened administrator panel."""
from __future__ import annotations

from django.contrib import admin

from apps.support_automation.models import (BotRunLog, DeliveryLog,
                                            SupportMessage, SupportTicket)


@admin.register(SupportTicket)
class SupportTicketAdmin(admin.ModelAdmin):
    list_display = ("reference", "channel", "subject", "status", "priority",
                    "intent", "ai_handled", "escalated", "last_activity_at")
    list_filter = ("channel", "status", "priority", "ai_handled", "escalated")
    search_fields = ("reference", "subject", "requester_email", "requester_phone", "external_ref")
    readonly_fields = ("created_at", "updated_at", "last_activity_at")


@admin.register(SupportMessage)
class SupportMessageAdmin(admin.ModelAdmin):
    list_display = ("ticket", "role", "channel", "created_at")
    list_filter = ("role", "channel")
    search_fields = ("body", "ticket__reference")
    raw_id_fields = ("ticket",)


@admin.register(DeliveryLog)
class DeliveryLogAdmin(admin.ModelAdmin):
    list_display = ("ticket", "channel", "provider", "destination", "ok", "created_at")
    list_filter = ("channel", "provider", "ok")
    search_fields = ("destination", "ticket__reference")


@admin.register(BotRunLog)
class BotRunLogAdmin(admin.ModelAdmin):
    list_display = ("bot", "action", "ok", "processed", "created_at")
    list_filter = ("bot", "ok")
