"""Growth Engine URL wiring — mounted at /api/v1/growth/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.growth import api

urlpatterns = [
    path("settings", api.settings_get),
    path("settings/update", api.settings_patch),
    # --- Self-Driving Profile topics ---
    path("topics", api.topics_list),
    path("topics/generate", api.topics_generate),
    path("topics/<uuid:topic_id>/approve", api.topic_approve),
    path("topics/<uuid:topic_id>/skip", api.topic_skip),
    path("topics/<uuid:topic_id>/publish", api.topic_publish),
    # --- profile audits ---
    path("audits", api.audits_list),
    path("audits/run", api.audits_run),
    path("audits/<uuid:audit_id>/apply", api.audit_apply),
    path("audits/<uuid:audit_id>/dismiss", api.audit_dismiss),
    # --- competitor radar ---
    path("radar", api.radar_state),
    path("radar/watch", api.radar_watch_add),
    path("radar/watch/<uuid:watch_id>/remove", api.radar_watch_remove),
    path("radar/digest", api.radar_digest_run),
    # --- predictive scheduling ---
    path("predictive/best-times", api.predictive_best_times),
    # --- outcome attribution ---
    path("outcome/summary", api.outcome_summary),
    path("outcome/links", api.outcome_link_create),
    # --- combined dashboard ---
    path("dashboard", api.dashboard),
]
