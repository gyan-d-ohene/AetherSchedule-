"""Admin registration for the Customer Close agent (platform-admin only)."""
from __future__ import annotations

from django.contrib import admin

from apps.customer_close.models import CcDeal, CcRun, CcVault, CrmLead


@admin.register(CrmLead)
class CrmLeadAdmin(admin.ModelAdmin):
    list_display = ("business_name", "segment", "status", "fit_score",
                    "est_monthly_value", "next_action_at", "updated_at")
    list_filter = ("status", "segment", "source")
    search_fields = ("business_name", "domain", "contact_email", "contact_name")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("assigned_operator",)


@admin.register(CcDeal)
class CcDealAdmin(admin.ModelAdmin):
    list_display = ("lead", "stage", "value_monthly", "won_at", "updated_at")
    list_filter = ("stage",)
    search_fields = ("lead__business_name",)
    raw_id_fields = ("lead",)


@admin.register(CcVault)
class CcVaultAdmin(admin.ModelAdmin):
    list_display = ("kind", "title", "lead", "source", "confidential", "updated_at")
    list_filter = ("kind", "confidential")
    search_fields = ("title", "content", "keywords")
    raw_id_fields = ("lead",)


@admin.register(CcRun)
class CcRunAdmin(admin.ModelAdmin):
    list_display = ("kind", "lead", "status", "prompt_tokens", "completion_tokens",
                    "duration_ms", "created_at")
    list_filter = ("kind", "status")
    date_hierarchy = "created_at"
    raw_id_fields = ("lead",)
