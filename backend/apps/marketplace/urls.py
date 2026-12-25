"""Marketplace URL wiring — mounted at /api/v1/marketplace/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.marketplace import api

urlpatterns = [
    path("catalog", api.catalog),
    path("catalog/<slug:slug>", api.catalog_detail),
    path("seller/register", api.seller_register),
    path("seller/verify-domain", api.seller_verify_domain),
    path("seller/payout", api.seller_payout),
    path("seller/listings", api.seller_listings),
    path("seller/listings/submit", api.seller_submit_listing),
    path("buy/<slug:slug>", api.buy),
    # governance (admin only)
    path("governance/queue", api.governance_queue),
    path("governance/decide/<uuid:listing_id>", api.governance_decide),
    path("governance/containers", api.governance_container_health),
    path("governance/revenue", api.governance_revenue),
]
