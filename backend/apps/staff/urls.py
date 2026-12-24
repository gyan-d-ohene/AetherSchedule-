"""staff.api URL wiring — included from config/urls.py with prefix /api/v1/.

Org scope travels in the path (``staff/<org_slug>/...``) so every endpoint is
unambiguously tenant-scoped; the trailing action segment on leave requests
(approve/reject/cancel) is declared before any conflicting literal."""
from django.urls import path

from apps.staff import api

urlpatterns = [
    path("staff/<slug:org_slug>/shifts", api.shifts_collection),
    path("staff/<slug:org_slug>/shifts/<int:shift_id>", api.shift_detail),
    path("staff/<slug:org_slug>/leave", api.leave_collection),
    path("staff/<slug:org_slug>/leave/<int:leave_id>/<str:action>", api.leave_action),
    path("staff/<slug:org_slug>/tasks", api.tasks_collection),
    path("staff/<slug:org_slug>/tasks/<int:task_id>", api.task_detail),
    path("staff/<slug:org_slug>/handover-notes", api.handover_collection),
]
