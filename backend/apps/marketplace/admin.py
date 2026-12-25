"""Admin registration for the connector marketplace — governance inside the
hardened administrator panel: approvals, security scans, container health,
commission revenue."""
from __future__ import annotations

from django.contrib import admin

from apps.marketplace.models import (CommissionLedger, ConnectorListing,
                                     ConnectorVersion, SandboxRun,
                                     SecurityScan, SellerProfile)


@admin.register(SellerProfile)
class SellerProfileAdmin(admin.ModelAdmin):
    list_display = ("display_name", "user", "domain", "domain_verification",
                    "is_suspended", "created_at")
    list_filter = ("domain_verification", "is_suspended")
    search_fields = ("display_name", "domain", "user__email")
    raw_id_fields = ("user",)


@admin.register(ConnectorListing)
class ConnectorListingAdmin(admin.ModelAdmin):
    list_display = ("name", "seller", "category", "status", "price_cents",
                    "install_count", "avg_rating", "updated_at")
    list_filter = ("status", "category")
    search_fields = ("name", "slug", "seller__display_name")
    raw_id_fields = ("seller",)


@admin.register(ConnectorVersion)
class ConnectorVersionAdmin(admin.ModelAdmin):
    list_display = ("listing", "version", "is_active", "created_at")
    search_fields = ("listing__slug", "version")
    raw_id_fields = ("listing",)


@admin.register(SecurityScan)
class SecurityScanAdmin(admin.ModelAdmin):
    list_display = ("version", "verdict", "reviewed_by", "created_at")
    list_filter = ("verdict", "reviewed_by")
    readonly_fields = ("automated_findings", "ai_review")
    raw_id_fields = ("version",)


@admin.register(SandboxRun)
class SandboxRunAdmin(admin.ModelAdmin):
    list_display = ("version", "outcome", "duration_ms", "cpu_seconds",
                    "memory_peak_mb", "created_at")
    list_filter = ("outcome", "network_policy")
    raw_id_fields = ("version",)


@admin.register(CommissionLedger)
class CommissionLedgerAdmin(admin.ModelAdmin):
    list_display = ("listing", "seller", "gross_cents", "commission_cents",
                    "net_cents", "state", "escrow_release_at", "released_at")
    list_filter = ("state",)
    search_fields = ("listing__slug", "paystack_reference", "transfer_reference")
    raw_id_fields = ("listing", "seller", "buyer_org")
