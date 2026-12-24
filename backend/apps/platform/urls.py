"""URL wiring for apps.platform — contract table docs/CONTRACTS.md §platform.api.

User-level, org-perm and platform-admin routes live here (prefix /api/v1 via
config.urls), together with the public API surface re-exported from
apps.platform.public_api (``public_urlpatterns`` → /api/v1/public/*).
Org-scoped collections are flat paths taking ``?org_slug=`` / body
``org_slug`` exactly as the contract specifies. Avatar serving and the ICS
feed are NOT versioned API routes — core/public_urls.py mounts them at the
SITE ROOT. No trailing slashes.
"""
from __future__ import annotations

from django.urls import path

from apps.platform import api, integrations_api, public_api

urlpatterns = [
    # --- public API (no auth) — re-exported from apps.platform.public_api ---
    *public_api.public_urlpatterns,
    # --- public integration surface: OAuth callback, gateway webhooks,
    #     concierge, public polls, SSO (2.1) ---
    *integrations_api.public_urlpatterns,
    # --- integrations hub (2.1) ---
    *integrations_api.urlpatterns,
    # --- notifications (user) — also exposed as /me/notifications per §accounts ---
    path("notifications", api.notifications_list),
    path("me/notifications", api.notifications_list),
    path("notifications/read-all", api.notifications_read_all),
    path("notifications/<uuid:notification_id>/read", api.notification_read),
    # --- API keys (perm api_keys.manage; org via ?org_slug= / body) ---
    path("api-keys", api.api_keys_collection),
    path("api-keys/<uuid:key_id>", api.api_keys_revoke),
    # --- webhooks (perm webhooks.manage; org via ?org_slug= / body) ---
    path("webhooks", api.webhooks_collection),
    path("webhooks/<uuid:webhook_id>", api.webhook_detail),
    path("webhooks/<uuid:webhook_id>/deliveries", api.webhook_deliveries),
    path("webhooks/<uuid:webhook_id>/test", api.webhook_test),
    # --- feature flags (user member of org) ---
    path("feature-flags", api.feature_flags_effective),
    # --- reports (perm reports.manage; org via ?org_slug= / body) ---
    path("reports/scheduled", api.reports_scheduled),
    path("reports/scheduled/<uuid:report_id>", api.reports_scheduled_detail),
    path("reports/generate", api.reports_generate),
    path("reports/generated", api.reports_generated_list),
    path("reports/generated/<uuid:report_id>/download", api.reports_generated_download),
    # --- analytics (auth) ---
    path("analytics/user", api.analytics_user),
    path("analytics/org/<slug:org_slug>", api.analytics_org),
    # --- platform admin (staff) ---
    # --- platform administration surface ------------------------------------------
    # REMOVED from the public API on purpose. Since V5 these operations are
    # served by the hardened Django administrator panel (apps.control.admin_site)
    # behind session auth + the ADMIN_IP_ALLOWLIST. Keeping them here would put
    # privileged infrastructure on the public attack surface. See docs/SECURITY.md.
]
