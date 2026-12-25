"""Lead Scout URL wiring — mounted at /api/v1/scout/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.lead_scout import api

urlpatterns = [
    path("status", api.scout_status),
    path("sources", api.sources_list),
    path("sources/create", api.sources_create),
    path("sources/<uuid:source_id>", api.source_detail),
    path("sources/<uuid:source_id>/run", api.source_run),
    path("runs", api.runs_list),
    path("runs/create", api.runs_create),
    path("signals", api.signals_list),
    path("signals/create", api.signals_create),
]
