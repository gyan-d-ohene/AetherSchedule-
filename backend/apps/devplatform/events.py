"""Webhook event registry + schema versions.

Every event delivered through the webhook system (and visible to the MCP
agent webhooks) is registered here with a versioned payload schema. The
registry powers:
  * event selection UIs and validation,
  * the webhook event schema registry endpoint (GET /api/v1/dev/event-schemas),
  * the SDK type bundles,
  * the OpenAI/Gemini/Bedrock tool-manifest generators.
"""
from __future__ import annotations

# (event, version, description, schema) — schema is a lightweight JSON-Schema-ish dict.
EVENT_REGISTRY: list[dict] = [
    {"event": "booking.created", "version": "1.0", "core": True,
     "description": "A booking was created (hold or confirmed depending on flow).",
     "schema": {"booking_id": "uuid", "event_type_id": "uuid", "org_slug": "string",
                "start": "iso8601", "end": "iso8601", "timezone": "string",
                "status": "hold|pending_approval|confirmed", "attendee": {"name": "string", "email": "string"}}},
    {"event": "booking.confirmed", "version": "1.0", "core": True,
     "description": "A booking moved into confirmed (auto or manual approval).",
     "schema": {"booking_id": "uuid", "start": "iso8601", "end": "iso8601"}},
    {"event": "booking.rescheduled", "version": "1.0", "core": True,
     "description": "A booking start/end changed.",
     "schema": {"booking_id": "uuid", "previous_start": "iso8601", "start": "iso8601"}},
    {"event": "booking.cancelled", "version": "1.0", "core": True,
     "description": "A booking was cancelled (host or guest).",
     "schema": {"booking_id": "uuid", "reason": "string|null", "cancelled_by": "host|guest|agent"}},
    {"event": "booking.completed", "version": "1.0", "core": True,
     "description": "A booking was marked completed.", "schema": {"booking_id": "uuid"}},
    {"event": "booking.no_show", "version": "1.0", "core": True,
     "description": "A booking was marked as a no-show.", "schema": {"booking_id": "uuid"}},
    {"event": "booking.created_by_agent", "version": "1.0", "core": False,
     "description": "A booking was created by an AI agent / MCP connector.",
     "schema": {"booking_id": "uuid", "connector_id": "uuid", "connector_name": "string"}},
    {"event": "waitlist.promoted", "version": "1.0", "core": True,
     "description": "A waitlist entry was promoted to a booking slot.",
     "schema": {"entry_id": "uuid", "booking_id": "uuid|null", "slot_start": "iso8601"}},
    {"event": "payment.succeeded", "version": "1.0", "core": False,
     "description": "A paid booking payment succeeded.",
     "schema": {"booking_id": "uuid", "amount": "integer", "currency": "string", "provider": "string"}},
    {"event": "payment.refunded", "version": "1.0", "core": False,
     "description": "A payment (full or partial) was refunded.",
     "schema": {"booking_id": "uuid", "amount": "integer", "currency": "string"}},
    {"event": "quota.exceeded", "version": "1.0", "core": False,
     "description": "The org consumed its monthly API call quota.",
     "schema": {"included_calls": "integer", "metered_calls": "integer", "overage_mode": "string"}},
    {"event": "quota.warning", "version": "1.0", "core": False,
     "description": "The org crossed a quota threshold (80% by default).",
     "schema": {"threshold": "integer", "used_calls": "integer", "included_calls": "integer"}},
    {"event": "invoice.paid", "version": "1.0", "core": False,
     "description": "A platform invoice was paid (subscription or overage).",
     "schema": {"invoice_id": "uuid", "amount": "integer", "currency": "string"}},
    {"event": "agent.handoff_requested", "version": "1.0", "core": False,
     "description": "An AI agent requested a human handoff with a contact payload.",
     "schema": {"connector_id": "uuid", "conversation_ref": "string", "contact": {"name": "string", "email": "string|null"}}},
    {"event": "app.installed", "version": "1.0", "core": False,
     "description": "A marketplace app was installed into an org.",
     "schema": {"app_slug": "string", "org_slug": "string", "scopes": "string[]"}},
    {"event": "app.uninstalled", "version": "1.0", "core": False,
     "description": "A marketplace app was uninstalled.",
     "schema": {"app_slug": "string", "org_slug": "string"}},
    {"event": "app.data_deleted", "version": "1.0", "core": False,
     "description": "Compliance: an app must delete data for an uninstalled org.",
     "schema": {"app_slug": "string", "org_slug": "string", "requested_by": "string"}},
    {"event": "handoff.requested", "version": "1.0", "core": False,
     "description": "Agent conversation handed off to a human with contact payload.",
     "schema": {"connector_id": "uuid", "contact": {"name": "string", "email": "string|null", "phone": "string|null"}}},
    {"event": "sandbox.booking.created", "version": "1.0", "core": False,
     "description": "A booking was created in the sandbox (test mode) — never delivered in live mode.",
     "schema": {"booking_id": "uuid", "event_type_id": "uuid", "start": "iso8601"}},
    {"event": "ping", "version": "1.0", "core": True,
     "description": "Configuration test ping sent from the dashboard webhook viewer "
                    "(POST /api/v1/dev/management/webhooks/{id}/ping). Receivers can "
                    "subscribe to it like any other event.",
     "schema": {"webhook_id": "uuid", "note": "string"}},
]

EVENT_NAMES = tuple(e["event"] for e in EVENT_REGISTRY)
EVENT_CORE = tuple(e["event"] for e in EVENT_REGISTRY if e["core"])
EVENT_INDEX = {e["event"]: e for e in EVENT_REGISTRY}
CURRENT_SCHEMA_VERSION = "1.0"


def is_valid_event(name: str) -> bool:
    return name in EVENT_INDEX


def events_for_family(family: str) -> tuple[str, ...]:
    if family == "all":
        return EVENT_NAMES
    return EVENT_CORE


def schema_payload(event: str) -> dict | None:
    return EVENT_INDEX.get(event)
