"""Django admin registration for the aether2050 agent-infrastructure app
(4.1 — previously no admin.py existed for these 14 models). Read-mostly:
the hash chain and lottery proofs are immutable audit artifacts, so all
mutation happens through the API; admin exposes inspection only."""
from django.contrib import admin

from apps.aether2050.models import (
    AgentIdentity,
    AgentTrustEvent,
    AgentWallet,
    AttentionBudget,
    AuditChainLink,
    BookingIntent,
    EventAccessPolicy,
    FreezeOrder,
    LotteryEntry,
    LotteryRound,
    Negotiation,
    StandingOrder,
    SuperpositionHold,
    WalletTxn,
)


@admin.register(AgentIdentity)
class AgentIdentityAdmin(admin.ModelAdmin):
    list_display = ("did", "name", "org", "status", "autonomy_level", "trust_score", "trust_tier", "last_seen_at")
    search_fields = ("did", "name", "org__name")
    list_filter = ("status", "autonomy_level", "trust_tier")

    def get_readonly_fields(self, request, obj=None):
        return ("did",)


@admin.register(AgentTrustEvent)
class AgentTrustEventAdmin(admin.ModelAdmin):
    list_display = ("identity", "kind", "weight", "scored_at")
    list_filter = ("kind",)


@admin.register(StandingOrder)
class StandingOrderAdmin(admin.ModelAdmin):
    list_display = ("name", "org", "action", "priority", "enabled", "hit_count", "last_hit_at")
    list_filter = ("action", "enabled")


@admin.register(AgentWallet)
class AgentWalletAdmin(admin.ModelAdmin):
    list_display = ("org", "balance_micros", "escrowed_micros", "currency", "forfeited_micros_lifetime")


@admin.register(WalletTxn)
class WalletTxnAdmin(admin.ModelAdmin):
    list_display = ("wallet", "kind", "amount_micros", "balance_after", "created_at")
    list_filter = ("kind",)

    def has_add_permission(self, request):
        return False  # txns are only created by the wallet service


@admin.register(FreezeOrder)
class FreezeOrderAdmin(admin.ModelAdmin):
    list_display = ("org", "scope", "active", "reason", "issued_by", "expires_at", "lifted_at")
    list_filter = ("scope", "active")


@admin.register(AuditChainLink)
class AuditChainLinkAdmin(admin.ModelAdmin):
    list_display = ("org", "seq", "payload_kind", "payload_hash", "sealed_at")
    search_fields = ("org__name", "payload_kind")

    def has_add_permission(self, request):
        return False  # chain links are sealed by the audit service only

    def has_delete_permission(self, request, obj=None):
        return False  # immutable hash chain


@admin.register(BookingIntent)
class BookingIntentAdmin(admin.ModelAdmin):
    list_display = ("org", "event_type_name", "status", "committed_start", "expires_at")
    list_filter = ("status",)


@admin.register(SuperpositionHold)
class SuperpositionHoldAdmin(admin.ModelAdmin):
    list_display = ("org", "label", "status", "observe_before", "collapse_policy")
    list_filter = ("status",)


@admin.register(Negotiation)
class NegotiationAdmin(admin.ModelAdmin):
    list_display = ("org", "counterparty_org", "status", "rounds", "settled_booking_id", "expires_at")
    list_filter = ("status",)


@admin.register(AttentionBudget)
class AttentionBudgetAdmin(admin.ModelAdmin):
    list_display = ("org", "subject_email", "max_meeting_minutes_per_day", "max_context_switches_per_day", "enabled")


@admin.register(LotteryRound)
class LotteryRoundAdmin(admin.ModelAdmin):
    list_display = ("org", "event_type", "slot_start", "capacity", "status", "draw_at")
    list_filter = ("status",)

    def get_exclude(self, request, obj=None):
        return ("seed_reveal_enc",)


@admin.register(LotteryEntry)
class LotteryEntryAdmin(admin.ModelAdmin):
    list_display = ("round", "entrant_kind", "entrant_ref", "personhood_verified", "won")
    list_filter = ("entrant_kind", "won")


@admin.register(EventAccessPolicy)
class EventAccessPolicyAdmin(admin.ModelAdmin):
    list_display = ("event_type", "org", "human_only", "require_personhood", "agent_quota_pct",
                    "min_trust_tier", "lottery_enabled")
    list_filter = ("human_only", "require_personhood", "lottery_enabled")
