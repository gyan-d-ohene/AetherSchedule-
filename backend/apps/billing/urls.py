"""Billing URL wiring — mounted at /api/v1/billing/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.billing import api

urlpatterns = [
    path("plans", api.plans),
    path("subscription", api.subscription_state),
    path("subscribe", api.subscribe),
    path("verify", api.verify),
    path("paystack/webhook", api.paystack_webhook),
    path("ai/usage", api.ai_usage),
    path("ai/topup", api.ai_topup),
    path("ai/topup/verify", api.ai_topup_verify),
    path("history", api.history),
]
