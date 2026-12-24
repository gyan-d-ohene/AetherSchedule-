"""Ops, DX and meta endpoints (features 14, 41-55, 91-100).

  GET  /api/v1/dev/openapi.json     — OpenAPI 3.1 spec (generated, feature 41)
  GET  /api/v1/dev/meta             — version, plan matrix, capabilities
  GET  /api/v1/dev/error-codes      — error dictionary (feature 55)
  GET  /api/v1/dev/event-schemas    — webhook schema registry (feature 97)
  GET  /api/v1/dev/tool-manifests   — OpenAI / Gemini / Bedrock tool manifests (64/65)
  POST /api/v1/dev/batch            — batch API (feature 53)
  GET  /api/v1/dev/status           — status page data (feature 50)
  GET  /api/v1/dev/uptime           — historical uptime (feature 94)
  GET  /api/v1/dev/maintenance      — maintenance windows (feature 96)
  GET  /api/v1/dev/changelog(.xml)  — changelog + RSS (feature 49)
  GET  /api/v1/dev/circuit-breakers — breaker states (ops visibility)
"""
from __future__ import annotations

import json as jsonlib

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import utcnow

from apps.devplatform import errors as errdict
from apps.devplatform import events as evreg
from apps.devplatform.errors import error_payload
from apps.devplatform.events import CURRENT_SCHEMA_VERSION
from apps.devplatform.models import (
    ChangelogEntry,
    CircuitBreakerState,
    MaintenanceWindow,
    StatusIncident,
    UptimeSample,
)
from apps.devplatform.plans import API_CURRENT_VERSION, API_MIN_SUPPORTED_VERSION, DEV_PLANS, PLAN_ORDER
from apps.devplatform.v1 import DevApiError, dev_route


# ----------------------------------------------------------------------------------
# OpenAPI 3.1 (feature 41) — generated from the route table + registry constants
# ----------------------------------------------------------------------------------

API_ROOT = "/api/v1/dev"


def _op(summary: str, *, tag: str, scopes: list[str] | None = None, params: list | None = None,
        body: dict | None = None, responses: dict | None = None, op_id: str | None = None,
        idempotent: bool = False, **_extra) -> dict:
    op: dict = {"summary": summary, "tags": [tag],
                "responses": responses or {"200": {"description": "Success"}}}
    if op_id:
        op["operationId"] = op_id
    if scopes:
        op["x-required-scopes"] = scopes
    if idempotent:
        op["x-idempotent"] = True
    if params:
        op["parameters"] = params
    if body:
        op["requestBody"] = {"required": True, "content": {"application/json": {"schema": body}}}
    return op


def openapi_spec() -> dict:
    cursor_param = {"name": "cursor", "in": "query", "schema": {"type": "string"},
                    "description": "Opaque cursor from next_cursor (feature 12)."}
    page_size_param = {"name": "page_size", "in": "query", "schema": {"type": "integer", "maximum": 200}}
    expand_param = {"name": "expand", "in": "query", "schema": {"type": "string"},
                    "description": "Comma-separated relations to expand (feature 13)."}
    fields_param = {"name": "fields", "in": "query", "schema": {"type": "string"},
                    "description": "Sparse fieldset: keep only these top-level keys (feature 13)."}
    booking_body = {"type": "object", "required": ["event_type_id", "start", "attendee"],
                    "properties": {"event_type_id": {"type": "string"},
                                   "start": {"type": "string", "format": "date-time"},
                                   "duration_minutes": {"type": "integer"},
                                   "attendee": {"type": "object", "properties": {
                                       "name": {"type": "string"}, "email": {"type": "string"},
                                       "timezone": {"type": "string"}}},
                                   "answers": {"type": "object"}}}

    paths = {
        "/me": {"get": _op("Credential introspection", tag="meta", op_id="me",
                           scopes=["any"])},
        "/event-types": {
            "get": _op("List event types", tag="event_types", op_id="listEventTypes",
                       scopes=["read:event_types"], params=[cursor_param, page_size_param, expand_param, fields_param]),
            "post": _op("Create event type", tag="event_types", op_id="createEventType",
                        scopes=["write:event_types"], idempotent=True,
                        body={"type": "object", "required": ["name"], "properties": {
                            "name": {"type": "string"}, "description": {"type": "string"},
                            "duration_minutes": {"type": "integer"}, "location_type": {"type": "string"},
                            "questions": {"type": "array", "items": {"type": "object"}}}}),
        },
        "/event-types/{event_type_id}": {
            "get": _op("Get event type", tag="event_types", op_id="getEventType", scopes=["read:event_types"]),
            "patch": _op("Update event type", tag="event_types", op_id="updateEventType", scopes=["write:event_types"]),
            "delete": _op("Delete event type", tag="event_types", op_id="deleteEventType", scopes=["write:event_types"]),
        },
        "/event-types/{event_type_id}/questions": {
            "get": _op("List custom fields (questions)", tag="event_types", op_id="listQuestions", scopes=["read:event_types"]),
            "post": _op("Add custom field", tag="event_types", op_id="addQuestion", scopes=["read:event_types"],
                        body={"type": "object", "required": ["label"], "properties": {
                            "label": {"type": "string"}, "type": {"type": "string"},
                            "required": {"type": "boolean"}, "options": {"type": "array", "items": {"type": "string"}}}}),
        },
        "/event-types/{event_type_id}/questions/{question_id}": {
            "delete": _op("Delete custom field", tag="event_types", op_id="deleteQuestion", scopes=["write:event_types"]),
        },
        "/availability": {"get": _op("List availability schedules", tag="availability", op_id="listAvailability",
                                     scopes=["read:availability"])},
        "/availability/{schedule_id}": {"patch": _op("Update rules/overrides/timezone", tag="availability",
                                                     op_id="updateAvailability", scopes=["write:availability"])},
        "/slots": {"get": _op("Query open slots", tag="availability", op_id="querySlots",
                              scopes=["read:availability"],
                              params=[{"name": "event_type_id", "in": "query", "required": True, "schema": {"type": "string"}},
                                      {"name": "from", "in": "query", "schema": {"type": "string", "format": "date-time"}},
                                      {"name": "to", "in": "query", "schema": {"type": "string", "format": "date-time"}}])},
        "/nl-slots": {"post": _op("Natural-language slot query", tag="availability", op_id="nlSlots",
                                  scopes=["read:availability"],
                                  body={"type": "object", "required": ["query", "event_type_id"],
                                        "properties": {"query": {"type": "string"},
                                                       "event_type_id": {"type": "string"},
                                                       "timezone": {"type": "string"}}})},
        "/bookings": {
            "get": _op("List bookings", tag="bookings", op_id="listBookings", scopes=["read:bookings"],
                       params=[cursor_param, {"name": "status", "in": "query", "schema": {"type": "string"}},
                               fields_param]),
            "post": _op("Create booking (hold-and-confirm aware; sandbox in test mode)", tag="bookings",
                        op_id="createBooking", scopes=["write:bookings"], idempotent=True, body=booking_body),
        },
        "/bookings/{booking_id}": {"get": _op("Get booking", tag="bookings", op_id="getBooking", scopes=["read:bookings"])},
        "/bookings/{booking_id}/reschedule": {
            "post": _op("Reschedule booking", tag="bookings", op_id="rescheduleBooking",
                        scopes=["write:bookings"], idempotent=True,
                        body={"type": "object", "required": ["start"], "properties": {"start": {"type": "string"}}})},
        "/bookings/{booking_id}/cancel": {
            "post": _op("Cancel booking", tag="bookings", op_id="cancelBooking",
                        scopes=["write:bookings"], idempotent=True,
                        body={"type": "object", "properties": {"reason": {"type": "string"}}})},
        "/bookings/{booking_id}/{action}": {
            "post": _op("Lifecycle action: approve | complete | no-show", tag="bookings", op_id="bookingAction",
                        scopes=["write:bookings"])},
        "/bookings/{booking_id}/seats": {"get": _op("Group-class seats", tag="bookings", op_id="bookingSeats",
                                                    scopes=["read:bookings"])},
        "/round-robin": {"get": _op("Round-robin fairness preview", tag="teams", op_id="roundRobinPreview",
                                    scopes=["read:event_types"])},
        "/holds": {"get": _op("List holds", tag="holds", op_id="listHolds", scopes=["read:holds"]),
                   "post": _op("Create hold (temporary slot reservation)", tag="holds", op_id="createHold",
                               scopes=["write:holds"], idempotent=True,
                               body={"type": "object", "required": ["event_type_id", "start"],
                                     "properties": {"event_type_id": {"type": "string"},
                                                    "start": {"type": "string"},
                                                    "ttl_seconds": {"type": "integer", "maximum": 3600}}})},
        "/holds/{hold_id}/release": {"post": _op("Release hold", tag="holds", op_id="releaseHold", scopes=["write:holds"])},
        "/scheduling-links": {"get": _op("List scheduling links", tag="scheduling_links", op_id="listLinks",
                                         scopes=["read:scheduling_links"]),
                              "post": _op("Create single-use/prefilled link", tag="scheduling_links", op_id="createLink",
                                          scopes=["write:scheduling_links"], idempotent=True,
                                          body={"type": "object", "required": ["event_type_id"],
                                                "properties": {"event_type_id": {"type": "string"},
                                                               "max_uses": {"type": "integer"},
                                                               "expires_at": {"type": "string"},
                                                               "prefill": {"type": "object"}}})},
        "/scheduling-links/{link_id}": {"delete": _op("Delete link", tag="scheduling_links", op_id="deleteLink",
                                                      scopes=["write:scheduling_links"])},
        "/waitlist": {"get": _op("List waitlist entries", tag="waitlist", op_id="listWaitlist", scopes=["read:waitlist"]),
                      "post": _op("Join waitlist", tag="waitlist", op_id="joinWaitlist", scopes=["write:waitlist"],
                                  idempotent=True,
                                  body={"type": "object", "required": ["event_type_id", "email"],
                                        "properties": {"event_type_id": {"type": "string"}, "email": {"type": "string"},
                                                       "name": {"type": "string"}}})},
        "/waitlist/{entry_id}/promote": {"post": _op("Promote waitlist entry", tag="waitlist", op_id="promoteWaitlist",
                                                     scopes=["write:waitlist"])},
        "/calendars": {"get": _op("Calendar connection status", tag="calendars", op_id="calendarsStatus",
                                  scopes=["read:calendars"])},
        "/workflows": {"get": _op("Workflow runs", tag="workflows", op_id="listWorkflowRuns", scopes=["read:workflows"])},
        "/routing-forms": {"get": _op("List routing forms", tag="routing_forms", op_id="listRoutingForms",
                                      scopes=["read:routing_forms"]),
                           "post": _op("Create routing form", tag="routing_forms", op_id="createRoutingForm",
                                       scopes=["write:routing_forms"], idempotent=True)},
        "/routing-forms/{form_id}/submit": {"post": _op("Qualify then route", tag="routing_forms",
                                                        op_id="submitRoutingForm", scopes=["write:routing_forms"])},
        # NOTE (4.1): the removed payments/billing surface (payments, coupons,
        # billing, billing/preview, billing/invoices) is no longer advertised
        # here — those routes were deleted from the platform and serving them
        # in the contract made the published spec disagree with the API.
        "/timezones": {"get": _op("IANA timezones with offsets (DST-safe)", tag="meta", op_id="timezones")},
        "/usage": {"get": _op("Current-period usage", tag="usage", op_id="currentUsage", scopes=["read:usage"])},
        "/batch": {"post": _op("Batch up to N operations per plan", tag="dx", op_id="batchExecute",
                               scopes=["batch:execute"])},
        "/mcp": {"post": _op("MCP JSON-RPC endpoint (connector token)", tag="mcp", op_id="mcpPost"),
                 "get": _op("MCP SSE channel", tag="mcp", op_id="mcpGet")},
        "/oauth/token": {"post": _op("OAuth token issuance", tag="oauth", op_id="oauthToken")},
        "/oauth/introspect": {"post": _op("RFC 7662 introspection", tag="oauth", op_id="oauthIntrospect")},
        "/oauth/revoke": {"post": _op("RFC 7009 revocation", tag="oauth", op_id="oauthRevoke")},
        "/directory": {"get": _op("Public app + agent directory", tag="marketplace", op_id="directory")},
        "/status": {"get": _op("Status page", tag="ops", op_id="status")},
        "/uptime": {"get": _op("Historical uptime", tag="ops", op_id="uptime")},
        "/maintenance": {"get": _op("Maintenance windows", tag="ops", op_id="maintenance")},
        "/changelog": {"get": _op("Changelog", tag="ops", op_id="changelog")},
        "/meta": {"get": _op("Platform metadata + plan matrix", tag="meta", op_id="meta")},
        "/error-codes": {"get": _op("Error code dictionary", tag="meta", op_id="errorCodes")},
        "/event-schemas": {"get": _op("Webhook event schema registry", tag="webhooks", op_id="eventSchemas")},
        "/tool-manifests": {"get": _op("Agent tool manifests (openai|gemini|bedrock)", tag="ai", op_id="toolManifests")},
    }

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "AetherSchedule Developer API",
            "version": API_CURRENT_VERSION,
            "description": "API-first scheduling platform. Version via the Aether-Version header "
                           f"(deprecation window 180 days; sunset floor {API_MIN_SUPPORTED_VERSION}).",
            "contact": {"name": "AetherSchedule Platform", "url": "/docs/developer-platform"},
        },
        "servers": [{"url": API_ROOT}],
        "components": {
            "securitySchemes": {
                "ApiKeyAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "sk_live_*"},
                "ConnectorAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "amcp_*"},
                "OAuthToken": {"type": "http", "scheme": "bearer", "bearerFormat": "aoat_*"},
            }
        },
        "security": [{"ApiKeyAuth": [], "ConnectorAuth": [], "OAuthToken": []}],
        "tags": [
            {"name": "meta"}, {"name": "event_types"}, {"name": "availability"}, {"name": "bookings"},
            {"name": "teams"}, {"name": "holds"}, {"name": "scheduling_links"}, {"name": "waitlist"},
            {"name": "calendars"}, {"name": "workflows"}, {"name": "routing_forms"}, {"name": "payments"},
            {"name": "usage"}, {"name": "billing"}, {"name": "webhooks"}, {"name": "oauth"}, {"name": "mcp"},
            {"name": "ai"}, {"name": "marketplace"}, {"name": "ops"}, {"name": "dx"},
        ],
        "x-idempotency": "POST endpoints marked x-idempotent accept an Idempotency-Key header (24h replay window).",
        "x-rate-limits": "Every response carries X-RateLimit-Limit / Remaining / Reset; per-key per-plan.",
        "paths": paths,
    }


@csrf_exempt
def openapi_json(request):
    return JsonResponse(openapi_json_payload(), safe=False)


def openapi_json_payload() -> dict:
    return openapi_spec()


# ----------------------------------------------------------------------------------
# meta + error dictionary + event schemas
# ----------------------------------------------------------------------------------

def meta(request):
    return JsonResponse({
        "service": "aetherschedule-developer-platform",
        "api_version": API_CURRENT_VERSION,
        "min_supported_version": API_MIN_SUPPORTED_VERSION,
        "deprecation_window_days": 180,
        "idempotency": "Idempotency-Key header on POSTs (24h)",
        "pagination": "cursor (page_size <= 200)",
        "auth": ["sk_live_ / sk_test_ bearer", "amcp_ connector tokens", "aoat_ oauth tokens", "pk_ publishable (widget only)"],
        "plans": [{"slug": slug, **{k: v for k, v in DEV_PLANS[slug].items()}} for slug in PLAN_ORDER],
        "endpoints": {"openapi": f"{API_ROOT}/openapi.json", "events": f"{API_ROOT}/event-schemas",
                      "errors": f"{API_ROOT}/error-codes"},
    })


def error_codes(request):
    return JsonResponse({
        "current_version": API_CURRENT_VERSION,
        "codes": [
            {"code": code, "http": entry["http"], "message": entry["message"],
             "remediation": entry["remediation"]}
            for code, entry in errdict.ERROR_CODES.items()
        ],
    })


def event_schemas(request):
    items = []
    for e in evreg.EVENT_REGISTRY:
        items.append({"event": e["event"], "version": e["version"], "core": e["core"],
                      "description": e["description"], "schema": e["schema"],
                      "deprecated": False, "current_version": CURRENT_SCHEMA_VERSION})
    return JsonResponse({"items": items, "total": len(items)})


# ----------------------------------------------------------------------------------
# tool manifests for agent platforms (features 64/65/45)
# ----------------------------------------------------------------------------------

def _openai_tools() -> list[dict]:
    tools = []
    for t in [
        ("check_availability", "List open slots for an event type.",
         {"event_type_id": {"type": "string"}, "from": {"type": "string"}, "to": {"type": "string"}},
         ["event_type_id"]),
        ("find_slots", "Natural-language availability, e.g. 'next Tuesday afternoon'.",
         {"query": {"type": "string"}, "event_type_id": {"type": "string"}, "timezone": {"type": "string"}},
         ["query", "event_type_id"]),
        ("create_booking", "Create a booking for a specific slot.",
         {"event_type_id": {"type": "string"}, "start": {"type": "string"},
          "attendee_email": {"type": "string"}, "attendee_name": {"type": "string"},
          "answers": {"type": "object"}},
         ["event_type_id", "start", "attendee_email"]),
        ("reschedule_booking", "Move a booking.",
         {"booking_id": {"type": "string"}, "new_start": {"type": "string"}},
         ["booking_id", "new_start"]),
        ("cancel_booking", "Cancel a booking.",
         {"booking_id": {"type": "string"}, "reason": {"type": "string"}}, ["booking_id"]),
    ]:
        name, desc, props, req = t
        tools.append({"type": "function", "function": {
            "name": name, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": req},
        }})
    return tools


def _gemini_tools() -> list[dict]:
    out = []
    for t in _openai_tools():
        fn = t["function"]
        out.append({
            "name": fn["name"], "description": fn["description"],
            "parameters": fn["parameters"],
        })
    return [{"functionDeclarations": out}]


def _bedrock_manifest() -> dict:
    return {
        "agentVersion": "1.0",
        "actionGroups": [{
            "actionGroupName": "aetherschedule",
            "description": "Availability and booking actions via the AetherSchedule Developer API.",
            "apiSchema": {
                "openapi": openapi_spec(),
            },
        }],
        "instructions": "Authenticate with an amcp_ connector token. Use check_availability before create_booking.",
    }


def tool_manifests(request):
    """GET /api/v1/dev/tool-manifests?type=openai|gemini|bedrock — generated
    from the OpenAPI/registry (feature 64/65/45: auto-generated manifests)."""
    kind = (request.GET.get("type") or "openai").strip().lower()
    if kind == "openai":
        return JsonResponse({"type": "openai", "tools": _openai_tools()})
    if kind == "gemini":
        return JsonResponse({"type": "gemini", "tools": _gemini_tools()})
    if kind == "bedrock":
        return JsonResponse({"type": "bedrock", **_bedrock_manifest()})
    return JsonResponse(error_payload("invalid_field", "type must be openai|gemini|bedrock",
                                      {"field": "type", "known": ["openai", "gemini", "bedrock"]}),
                        status=400)


# ----------------------------------------------------------------------------------
# batch API (feature 53)
# ----------------------------------------------------------------------------------

@csrf_exempt
def batch_endpoint(request):
    """POST /api/v1/dev/batch — up to N sub-operations executed in order.
    Each op: {"method": "GET|POST|PATCH|DELETE", "path": "/bookings/...", "body": {...}}.
    Responses are per-op status + body; a failing op does not abort the batch.
    Path is relative to /api/v1/dev."""
    from apps.devplatform.v1 import dev_route  # noqa: F401 (documentation parity)

    if request.method != "POST":
        return JsonResponse(error_payload("method_not_allowed"), status=405)
    try:
        ctx = resolve_ctx(request)
    except DevAuthError as exc:
        return JsonResponse(exc.payload, status=401)

    from apps.devplatform.plans import get_plan, resolve_dev_plan_slug

    plan = get_plan(resolve_dev_plan_slug(ctx.org))
    max_ops = int(plan.get("batch_ops", 10) or 10)
    if not ctx.scope_allows("batch:execute"):
        return JsonResponse(error_payload("scope_required", details={"scope": "batch:execute"}), status=403)

    try:
        body = jsonlib.loads(request.body.decode() or "{}")
    except Exception:
        return JsonResponse(error_payload("invalid_body"), status=400)
    ops = body.get("operations")
    if not isinstance(ops, list) or not ops:
        return JsonResponse(error_payload("invalid_body", "operations must be a non-empty list."), status=400)
    if len(ops) > max_ops:
        return JsonResponse(error_payload("batch_too_large",
                                          details={"max_operations": max_ops, "plan": ctx.plan_slug,
                                                   "upgrade": {"feature": "batch_ops", "required_plan": "power" if max_ops == 10 else "scale"}}),
                            status=400)

    results = []
    for idx, op in enumerate(ops[:max_ops]):
        results.append(_exec_batch_op(request, ctx, op, idx))
    return JsonResponse({"operations": results})


def _exec_batch_op(request, ctx, op: dict, idx: int) -> dict:
    from django.test import RequestFactory

    from django.urls import resolve as url_resolve
    from django.urls.exceptions import Resolver404

    method = str(op.get("method") or "GET").upper()
    path = str(op.get("path") or "")
    if not path.startswith("/"):
        return {"index": idx, "status": 400, "body": error_payload("invalid_field", "path must start with /")}
    full_path = f"{API_ROOT}{path}" if not path.startswith(API_ROOT) else path
    try:
        factory = RequestFactory()
        data = None
        if method in ("POST", "PATCH", "DELETE", "PUT"):
            data = op.get("body") if op.get("body") is not None else {}
        kwargs = {"data": jsonlib.dumps(data or {}), "content_type": "application/json"} if method != "GET" else {}
        sub_req = factory.generic(method, full_path, **kwargs)
        for h in ("HTTP_AUTHORIZATION", "HTTP_X_API_KEY", "HTTP_IDEMPOTENCY_KEY", "HTTP_X_FORWARDED_FOR"):
            if h in request.META:
                sub_req.META[h] = request.META[h]
        sub_req.META["REMOTE_ADDR"] = request.META.get("REMOTE_ADDR", "")
        sub_req.dev_ctx = ctx
        view, args, kwargs_match = url_resolve(full_path)
        response = view(sub_req, *args, **kwargs_match)
        try:
            payload = jsonlib.loads(response.content.decode())
        except Exception:  # noqa: BLE001
            payload = {}
        return {"index": idx, "status": response.status_code, "body": payload}
    except Resolver404:
        return {"index": idx, "status": 404, "body": error_payload("not_found", "No such endpoint.",
                                                                  {"path": full_path})}
    except Exception as exc:  # noqa: BLE001
        return {"index": idx, "status": 500, "body": error_payload("internal_error", str(exc)[:200])}


def resolve_ctx(request):
    from apps.devplatform.auth import DevAuthError, resolve_dev_context

    return resolve_dev_context(request)


from apps.devplatform.auth import DevAuthError  # noqa: E402  (used above)


# ----------------------------------------------------------------------------------
# status page + uptime + maintenance + changelog (features 49/50/94/96)
# ----------------------------------------------------------------------------------

COMPONENTS = ("api", "engine", "webhooks", "mcp", "marketplace", "dashboard", "oauth")


def status_page(request):
    """Status page (feature 50). Components degrade ONLY when an active
    incident lists them in its components[]; with no matching incident every
    component reports "operational". The overall status flips to "degraded"
    only when at least one component is degraded."""
    now = utcnow()
    active = list(StatusIncident.objects.filter(status__in=("investigating", "identified", "monitoring"))[:10])
    recent = StatusIncident.objects.all()[:20]
    windows = MaintenanceWindow.objects.filter(end_at__gte=now)[:5]
    uptime_90d = _uptime_summary(90)
    impacted = {str(c) for i in active for c in (i.components or [])}
    components = [{"name": c, "status": "degraded" if c in impacted else "operational"} for c in COMPONENTS]
    return JsonResponse({
        "status": "degraded" if any(c["status"] == "degraded" for c in components) else "operational",
        "components": components,
        "active_incidents": [_incident_dict(i) for i in active],
        "incidents": [_incident_dict(i) for i in recent],
        "maintenance_windows": [_maintenance_dict(w) for w in windows],
        "uptime_90d": uptime_90d,
        "updated_at": now.isoformat(),
    })


def _incident_dict(i) -> dict:
    return {"id": str(i.id), "title": i.title, "severity": i.severity, "status": i.status,
            "components": list(i.components or []), "started_at": i.started_at.isoformat(),
            "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None, "body": i.body}


def _maintenance_dict(w) -> dict:
    return {"id": str(w.id), "title": w.title, "body": w.body, "components": list(w.components or []),
            "start_at": w.start_at.isoformat(), "end_at": w.end_at.isoformat()}


def _uptime_summary(days: int) -> list[dict]:
    from datetime import timedelta

    from django.db.models import Sum

    since = utcnow() - timedelta(days=days)
    out = []
    for svc in ("api", "engine", "webhooks"):
        rows = UptimeSample.objects.filter(service=svc, hour__gte=since)
        agg = rows.aggregate(checks=Sum("checks"), failures=Sum("failures"), lat=Sum("latency_p95_ms"))
        checks = int(agg["checks"] or 0)
        failures = int(agg["failures"] or 0)
        pct = 100.0 if checks == 0 else round(100 * (checks - failures) / checks, 3)
        out.append({"service": svc, "checks": checks, "failures": failures,
                    "uptime_pct": pct, "p95_latency_ms": None})
    return out


def uptime_history(request):
    """GET /api/v1/dev/uptime?days=30&service=api — historical uptime (94)."""
    from datetime import timedelta

    try:
        days = min(365, max(1, int(request.GET.get("days", 30))))
    except ValueError:
        days = 30
    svc = request.GET.get("service") or "api"
    since = utcnow() - timedelta(days=days)
    rows = UptimeSample.objects.filter(service=svc, hour__gte=since).order_by("hour")[:1000]
    total_checks = sum(r.checks for r in rows)
    total_failures = sum(r.failures for r in rows)
    return JsonResponse({
        "service": svc, "days": days,
        "uptime_pct": 100.0 if total_checks == 0 else round(100 * (total_checks - total_failures) / total_checks, 3),
        "samples": [{"hour": r.hour.isoformat(), "checks": r.checks, "failures": r.failures} for r in rows],
    })


def maintenance_windows(request):
    now = utcnow()
    upcoming = MaintenanceWindow.objects.filter(end_at__gte=now)[:10]
    return JsonResponse({"items": [_maintenance_dict(w) for w in upcoming]})


def changelog(request):
    entries = ChangelogEntry.objects.all()[:50]
    return JsonResponse({
        "items": [{
            "version": e.version, "title": e.title, "breaking": e.breaking,
            "api_version": e.api_version, "published_at": e.published_at.isoformat(),
            "body": e.body_md,
        } for e in entries],
    })


def changelog_rss(request):
    """RSS feed (feature 49) — breaking changes highlighted."""
    entries = ChangelogEntry.objects.all()[:30]
    items = []
    for e in entries:
        title = f"{'[BREAKING] ' if e.breaking else ''}{e.version} — {e.title}"
        items.append(
            "<item>"
            f"<title>{_xml_escape(title)}</title>"
            f"<guid isPermaLink=\"false\">aether-changelog-{e.version}</guid>"
            f"<pubDate>{e.published_at.strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate>"
            f"<description>{_xml_escape(e.body_md[:800])}</description>"
            "</item>"
        )
    xml = (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>"
        "<rss version=\"2.0\"><channel>"
        "<title>AetherSchedule API Changelog</title>"
        "<link>/api/v1/dev/changelog</link>"
        "<description>Release notes and breaking changes for the AetherSchedule Developer API</description>"
        + "".join(items) + "</channel></rss>"
    )
    return HttpResponse(xml, content_type="application/rss+xml")


def _xml_escape(value: str) -> str:
    return (value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\"", "&quot;")


def circuit_breakers_view(request):
    """Ops visibility into circuit breakers (feature 92)."""
    rows = CircuitBreakerState.objects.all()
    return JsonResponse({"items": [{"name": r.name, "state": r.state, "failures": r.failures,
                                    "opened_at": r.opened_at.isoformat() if r.opened_at else None,
                                    "updated_at": r.updated_at.isoformat()} for r in rows]})
