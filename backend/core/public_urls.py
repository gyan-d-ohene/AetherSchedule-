"""Public (unauthenticated) route wiring, included from config/urls.py at the
SITE ROOT (not under /api/v1).

The public API surface (public/site, public/legal, ...) is owned by
apps.platform.public_api (``public_urlpatterns``) and is mounted twice:
under /api/v1/ by apps.platform.urls AND here at the root — while avatar
serving and the calendar feed exist ONLY at the site root:
  * booking pages link avatars as /uploads/avatars/<file>;
  * external calendar apps subscribe to /feeds/<token>.ics.
This module is pure wiring; all views live in apps.platform.public_api.
"""
from __future__ import annotations

from django.urls import path, re_path

from apps.mobile import media as media_views
from apps.platform import public_api

urlpatterns = [
    # --- public API surface (re-exported from apps.platform.public_api) ---
    *public_api.public_urlpatterns,
    # --- avatar serving (traversal-safe; site root only) ---
    path("uploads/avatars/<str:filename>", public_api.avatar_response),
    # --- mobile media serving: /uploads/mobile/<videos|images|stories>/<file> ---
    path("uploads/mobile/<str:filename>", media_views.media_response),
    # --- per-user calendar feed: /feeds/<token>.ics ---
    re_path(r"^feeds/(?P<token>[^/]+)\.ics$", public_api.calendar_feed),
]
