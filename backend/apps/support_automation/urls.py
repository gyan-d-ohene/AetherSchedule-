"""Support automation URL wiring — mounted at /api/v1/support/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.support_automation import api

urlpatterns = [
    path("email/inbound", api.email_inbound),
    path("whatsapp/webhook", api.whatsapp_webhook),
    path("voice/webhook", api.voice_webhook),
    path("tickets", api.tickets_list),
    path("tickets/<uuid:ticket_id>", api.ticket_detail),
    path("tickets/<uuid:ticket_id>/reply", api.ticket_reply),
    path("tickets/<uuid:ticket_id>/state", api.ticket_state),
    # --- AI → human handoff (One-inbox Human Handoff) ---
    path("handoff-queue", api.handoff_queue),
    path("handoff/<uuid:ticket_id>/claim", api.handoff_claim),
    path("handoff/<uuid:ticket_id>/suggest", api.handoff_suggest),
    path("handoff/<uuid:ticket_id>/send", api.handoff_send),
]
