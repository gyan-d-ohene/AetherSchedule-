"""Customer Close URL wiring — mounted at /api/v1/cc/ (config.urls).

INTERNAL ONLY: every handler is staff-gated (IsPlatformAdmin). Not exposed
to the mobile app, the marketplace, or any public documentation.
"""
from __future__ import annotations

from django.urls import path

from apps.customer_close import api

urlpatterns = [
    path("status", api.cc_status),
    path("leads", api.leads_list),
    path("leads/create", api.leads_create),
    path("leads/<uuid:lead_id>", api.lead_detail),
    path("leads/<uuid:lead_id>/research", api.lead_research),
    path("leads/<uuid:lead_id>/negotiate", api.lead_negotiate),
    path("leads/<uuid:lead_id>/close-check", api.lead_close_check),
    path("leads/<uuid:lead_id>/voice-script", api.lead_voice_script),
    path("leads/<uuid:lead_id>/profile", api.lead_profile),
    path("leads/<uuid:lead_id>/orchestrate", api.lead_orchestrate),
    path("hunt/plan", api.hunt_plan),
    path("pipeline/simulate", api.pipeline_simulate),
    path("metrics/summary", api.metrics_summary),
    path("vault", api.vault_list),
    path("vault/ingest", api.vault_ingest),
    # --- voice engine (Coqui XTTS v2 + fallbacks) ---
    path("voice/profiles", api.voice_profile_create),
    path("voice/profiles/list", api.voice_profiles_list),
    path("voice/synthesize", api.voice_synthesize),
    path("voice/messages/<uuid:message_id>", api.voice_message_detail),
    # --- operator SDK (sandboxed desktop automation) ---
    path("operator/status", api.operator_status),
    path("operator/session", api.operator_session_start),
    path("operator/session/<uuid:session_id>/act", api.operator_session_act),
    # --- LinkedIn (house research, daily topics, profile audits) ---
    path("linkedin/status", api.linkedin_status),
    path("linkedin/auth-url", api.linkedin_auth_url),
    path("linkedin/oauth/callback", api.linkedin_oauth_callback),
    path("linkedin/research", api.linkedin_research),
    path("linkedin/topic", api.linkedin_topic),
    path("linkedin/profile-audit", api.linkedin_profile_audit),
    path("runs", api.runs_list),
]
