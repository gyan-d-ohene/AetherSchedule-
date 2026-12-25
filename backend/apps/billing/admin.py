"""Admin registration for billing — subscriptions, usage ledger, credit packs,
webhook events. Operators manage tiers via Configuration; these pages give
full revenue visibility inside the hardened administrator panel."""
from __future__ import annotations

from django.contrib import admin

from apps.billing.models import AiCreditPack, AiUsageLog, BillingEvent, Subscription


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("org", "tier", "status", "current_period_end", "next_billing_date", "created_at")
    list_filter = ("tier", "status")
    search_fields = ("org__name", "org__slug", "paystack_customer_code", "paystack_subscription_code")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("org",)


@admin.register(AiUsageLog)
class AiUsageLogAdmin(admin.ModelAdmin):
    list_display = ("surface", "org", "user", "model", "prompt_tokens",
                    "completion_tokens", "total_tokens", "created_at")
    list_filter = ("surface", "model")
    search_fields = ("org__slug", "user__email", "conversation_id", "message_id")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("org", "user", "credit_pack")
    date_hierarchy = "created_at"


@admin.register(AiCreditPack)
class AiCreditPackAdmin(admin.ModelAdmin):
    list_display = ("org", "user", "requests_purchased", "credits_remaining",
                    "amount_paid", "status", "expires_at", "created_at")
    list_filter = ("status",)
    search_fields = ("org__slug", "paystack_reference")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("org", "user")


@admin.register(BillingEvent)
class BillingEventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "reference", "processed", "created_at")
    list_filter = ("event_type", "processed")
    search_fields = ("reference",)
    readonly_fields = ("payload", "created_at", "updated_at")
