"""Developer Platform URL routing (all mounted at /api/v1/dev/... plus /mcp).

Sections
  A. developer resource API (credential auth: sk_ / aoat_ / amcp_)
  B. dashboard management API (user JWT + RBAC)
  C. OAuth2 (public + consent)
  D. MCP server
  E. public DX/ops endpoints (openapi, meta, status, changelog, manifests)
"""
from django.urls import path

from apps.devplatform import (
    api_billing,
    api_control,
    api_integrations,
    api_keys,
    api_marketplace,
    api_mcp,
    api_mgmt,
    api_oauth,
    api_ops,
    api_resources,
    api_webhooks,
)
from apps.aether2050 import api_2050

# ----------------------------------------------------------------------------------
# A. developer resource API
# ----------------------------------------------------------------------------------

resource_urls = [
    path("me", api_resources.me),
    path("timezones", api_resources.timezones_list),

    path("event-types", api_resources.event_types_collection),
    path("event-types/<uuid:event_type_id>", api_resources.event_type_detail),
    path("event-types/<uuid:event_type_id>/questions", api_resources.event_type_questions),
    path("event-types/<uuid:event_type_id>/questions/<str:question_id>", api_resources.event_type_question_delete),
    path("event-types/<uuid:event_type_id>/update", api_resources.event_type_update),
    path("event-types/<uuid:event_type_id>/delete", api_resources.event_type_delete),

    path("availability", api_resources.availability_list),
    path("availability/<uuid:schedule_id>/update", api_resources.availability_update),
    path("slots", api_resources.slots_query),
    path("nl-slots", api_resources.nl_slots),

    path("bookings", api_resources.bookings_collection),
    path("bookings/create", api_resources.booking_create),
    path("bookings/<uuid:booking_id>", api_resources.booking_detail),
    path("bookings/<uuid:booking_id>/reschedule", api_resources.booking_reschedule),
    path("bookings/<uuid:booking_id>/cancel", api_resources.booking_cancel),
    path("bookings/<uuid:booking_id>/action/<str:action>", api_resources.booking_lifecycle),
    path("bookings/<uuid:booking_id>/seats", api_resources.booking_seats),
    path("round-robin", api_resources.round_robin_preview),

    path("holds", api_resources.holds_collection),
    path("holds/<uuid:hold_id>/release", api_resources.hold_release),

    path("scheduling-links", api_resources.scheduling_links_collection),
    path("scheduling-links/<uuid:link_id>/delete", api_resources.scheduling_link_delete),

    path("waitlist", api_resources.waitlist_list),
    path("waitlist/join", api_resources.waitlist_join),
    path("waitlist/<uuid:entry_id>/promote", api_resources.waitlist_promote),

    path("calendars", api_resources.calendars_status),
    path("workflows", api_resources.workflows_collection),
    path("routing-forms", api_resources.routing_forms_collection),
    path("routing-forms/<uuid:form_id>/submit", api_resources.routing_form_submit),
    # Payment and coupon routes are not registered in this API surface.

    path("usage", api_billing.usage_current),
    # Billing routes are not registered in this API surface.

    # --- v3.3 Aether 2050 (AI-proof layer) ---
    path("agents", api_2050.agents_collection),
    path("agents/<uuid:agent_id>", api_2050.agent_detail),
    path("agents/<uuid:agent_id>/attest", api_2050.agent_attest),
    path("agents/<uuid:agent_id>/revoke", api_2050.agent_revoke),
    path("agents/<uuid:agent_id>/card", api_2050.agent_card_view),
    path("agents/<uuid:agent_id>/trust-events", api_2050.agent_trust_events),
    path("agents/rescore", api_2050.agents_rescore),

    path("wallet", api_2050.wallet_view),
    path("wallet/topup", api_2050.wallet_topup),
    path("wallet/txns", api_2050.wallet_txns),

    path("standing-orders", api_2050.standing_orders_collection),
    path("standing-orders/evaluate", api_2050.standing_order_evaluate),
    path("standing-orders/<uuid:order_id>", api_2050.standing_order_detail),

    path("freeze", api_2050.freeze_collection),
    path("freeze/<uuid:freeze_id>", api_2050.freeze_detail),

    path("audit-chain", api_2050.audit_chain),

    path("intents", api_2050.intents_collection),
    path("intents/<uuid:intent_id>", api_2050.intent_detail),
    path("intents/<uuid:intent_id>/commit", api_2050.intent_commit),

    path("superpositions", api_2050.superpositions_collection),
    path("superpositions/<uuid:sup_id>", api_2050.superposition_detail),
    path("superpositions/<uuid:sup_id>/collapse", api_2050.superposition_collapse),
    path("superpositions/<uuid:sup_id>/release", api_2050.superposition_release),

    path("negotiations", api_2050.negotiations_collection),
    path("negotiations/<uuid:neg_id>", api_2050.negotiation_detail),
    path("negotiations/<uuid:neg_id>/counter", api_2050.negotiation_counter),
    path("negotiations/<uuid:neg_id>/accept", api_2050.negotiation_accept),
    path("negotiations/<uuid:neg_id>/reject", api_2050.negotiation_reject),
    path("negotiations/<uuid:neg_id>/settle", api_2050.negotiation_settle),

    path("lotteries", api_2050.lotteries_collection),
    path("lotteries/<uuid:round_id>", api_2050.lottery_detail),
    path("lotteries/<uuid:round_id>/entries", api_2050.lottery_entries),
    path("lotteries/<uuid:round_id>/draw", api_2050.lottery_draw),
    path("lotteries/<uuid:round_id>/verify", api_2050.lottery_verify),

    path("attention-budgets", api_2050.attention_collection),
    path("attention-budgets/<uuid:budget_id>", api_2050.attention_detail),
    path("wellbeing/score", api_2050.wellbeing_score),

    path("access-policies", api_2050.access_policies_collection),
    path("access-policies/<uuid:policy_id>", api_2050.access_policy_detail),
]

# ----------------------------------------------------------------------------------
# B. dashboard management API (user JWT)
# ----------------------------------------------------------------------------------

mgmt_urls = [
    # API keys v2
    path("management/keys", api_keys.keys_collection),
    path("management/keys/<uuid:key_id>", api_keys.key_detail),
    path("management/keys/<uuid:key_id>/rotate", api_keys.key_rotate),
    path("management/keys/<uuid:key_id>/usage", api_keys.key_usage),
    # webhooks v2
    path("management/webhooks", api_webhooks.webhooks_collection),
    path("management/webhooks/<uuid:webhook_id>", api_webhooks.webhook_detail),
    path("management/webhooks/<uuid:webhook_id>/deliveries", api_webhooks.webhook_deliveries),
    path("management/webhooks/<uuid:webhook_id>/deliveries/<uuid:delivery_id>/resend", api_webhooks.webhook_resend),
    path("management/webhooks/<uuid:webhook_id>/ping", api_webhooks.webhook_ping),
    # MCP/AI connectors
    path("management/connectors", api_mgmt.connectors_collection),
    path("management/connectors/<uuid:connector_id>", api_mgmt.connector_detail),
    path("management/connectors/<uuid:connector_id>/regenerate", api_mgmt.connector_regenerate),
    path("management/connectors/<uuid:connector_id>/actions", api_mgmt.connector_actions),
    path("management/consent-ledger", api_mgmt.consent_ledger),
    # marketplace apps
    path("management/apps", api_marketplace.apps_collection),
    path("management/apps/<uuid:app_id>", api_marketplace.app_detail),
    path("management/apps/<uuid:app_id>/installs", api_marketplace.app_installs),
    path("management/apps/<uuid:app_id>/analytics", api_marketplace.app_analytics),
    path("management/installs/<uuid:install_id>/uninstall", api_marketplace.app_uninstall),
    path("management/payouts", api_marketplace.payouts_list),
    path("management/profile", api_marketplace.developer_profile_view),
    # dashboards
    path("management/request-logs", api_mgmt.request_logs),
    path("management/usage", api_mgmt.usage_dashboard),
    path("management/graphql", api_mgmt.graphql_playground),
    path("management/playground/seed", api_mgmt.playground_seed),
    path("management/onboarding", api_mgmt.onboarding_checklist),
]

# ----------------------------------------------------------------------------------
# C. OAuth2
# ----------------------------------------------------------------------------------

oauth_urls = [
    path("oauth/token", api_oauth.oauth_token),
    path("oauth/introspect", api_oauth.oauth_introspect),
    path("oauth/revoke", api_oauth.oauth_revoke),
    path("oauth/authorize", api_oauth.oauth_authorize),
    path("oauth/consent", api_oauth.oauth_consent),
    path("oauth/consent-preview", api_marketplace.consent_screen_data),
]

# ----------------------------------------------------------------------------------
# D. MCP server
# ----------------------------------------------------------------------------------

mcp_urls = [
    path("mcp", api_mcp.mcp_endpoint),
]

# ----------------------------------------------------------------------------------
# D2. Slack connector + widget config
# ----------------------------------------------------------------------------------

integration_urls = [
    path("integrations/slack", api_integrations.slack_events),
    path("widget/config", api_integrations.widget_config),
]

# ----------------------------------------------------------------------------------
# E. public DX / ops endpoints
# ----------------------------------------------------------------------------------

public_urls = [
    path("openapi.json", api_ops.openapi_json),
    path("meta", api_ops.meta),
    path("error-codes", api_ops.error_codes),
    path("event-schemas", api_ops.event_schemas),
    path("tool-manifests", api_ops.tool_manifests),
    path("batch", api_ops.batch_endpoint),
    path("status", api_ops.status_page),
    path("uptime", api_ops.uptime_history),
    path("maintenance", api_ops.maintenance_windows),
    path("changelog", api_ops.changelog),
    path("changelog/rss", api_ops.changelog_rss),
    path("circuit-breakers", api_ops.circuit_breakers_view),
    path("directory", api_marketplace.directory),
    path("axioms", api_2050.axioms_view),  # 2050: public machine-readable constitution
]

urlpatterns = resource_urls + mgmt_urls + oauth_urls + mcp_urls + integration_urls + public_urls
