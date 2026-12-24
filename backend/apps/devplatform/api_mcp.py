"""Official MCP server (features 56-58, 26-31 of agents).

Model Context Protocol over Streamable HTTP (JSON-RPC 2.0):
  POST /api/v1/dev/mcp   — initialize / tools/list / tools/call / ping
  GET  /api/v1/dev/mcp   — SSE stream announcing the message endpoint; browsers
                           cannot set Authorization headers on EventSource, so
                           the GET channel also accepts `?token=<connector
                           token>` (constant-time compared against the stored
                           token hash; the token is never logged).

Auth: per-connector bearer token `amcp_<hex>.<secret>` (feature 58) — created
in the developer dashboard, revocable instantly (kill switch). Tenant scope is
the connector's org. Every tool call is attributed in dev_mcp_action_logs
(feature 41) and gated by the connector policy engine (confirmation, quiet
hours, daily caps, event-type allowlist).
"""
from __future__ import annotations

import json as jsonlib

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from aether_shared.utils import constant_time_eq, hash_token, utcnow

from apps.devplatform.auth import DevAuthError, resolve_dev_context, _bearer_raw
from apps.devplatform.mcp_flow import consume_confirmation_token, connector_confirmation_required, record_mcp_action
from apps.devplatform.models import McpConnector

PROTOCOL_VERSION = "2025-03-26"
SERVER_INFO = {"name": "aether-mcp", "version": "1.0.0", "title": "AetherSchedule MCP Server"}

TOOLS: list[dict] = [
    {
        "name": "check_availability",
        "description": "List open slots for an AetherSchedule event type within a time window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_type_id": {"type": "string", "description": "Event type id (from list_event_types)"},
                "from": {"type": "string", "description": "Window start, ISO 8601"},
                "to": {"type": "string", "description": "Window end, ISO 8601"},
                "days": {"type": "integer", "description": "Search horizon in days (default 14)"},
            },
            "required": ["event_type_id"],
        },
    },
    {
        "name": "list_event_types",
        "description": "List bookable event types of the connected business.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "find_slots",
        "description": "Natural-language availability query, e.g. 'next Tuesday afternoon'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "event_type_id": {"type": "string"},
                "timezone": {"type": "string"},
            },
            "required": ["query", "event_type_id"],
        },
    },
    {
        "name": "create_booking",
        "description": "Book a slot. Pass confirmation_token when the connector requires "
                       "explicit human confirmation before booking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_type_id": {"type": "string"},
                "start": {"type": "string", "description": "Slot start, ISO 8601"},
                "attendee_name": {"type": "string"},
                "attendee_email": {"type": "string"},
                "attendee_timezone": {"type": "string"},
                "answers": {"type": "object", "description": "Custom question answers"},
                "confirmation_token": {"type": "string"},
            },
            "required": ["event_type_id", "start", "attendee_email"],
        },
    },
    {
        "name": "reschedule_booking",
        "description": "Move a booking to a new start time.",
        "inputSchema": {
            "type": "object",
            "properties": {"booking_id": {"type": "string"}, "new_start": {"type": "string"}},
            "required": ["booking_id", "new_start"],
        },
    },
    {
        "name": "cancel_booking",
        "description": "Cancel a booking with an optional reason.",
        "inputSchema": {
            "type": "object",
            "properties": {"booking_id": {"type": "string"}, "reason": {"type": "string"}},
            "required": ["booking_id"],
        },
    },
    {
        "name": "request_handoff",
        "description": "Hand the conversation to a human: records a handoff event with a contact payload.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "contact_name": {"type": "string"},
                "contact_email": {"type": "string"},
                "contact_phone": {"type": "string"},
                "note": {"type": "string"},
            },
            "required": ["contact_email"],
        },
    },
    {
        "name": "propose_intent",
        "description": "v3.3 (Aether 2050): submit a declarative booking intent — constraints and priorities, not slot racing. Returns ranked options with explanations (axiom A6).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_type_id": {"type": "string"},
                "attendee_email": {"type": "string"},
                "constraints": {
                    "type": "object",
                    "properties": {
                        "window_start": {"type": "string"}, "window_end": {"type": "string"},
                        "durations": {"type": "array", "items": {"type": "integer"}},
                        "timezone": {"type": "string"},
                        "priority": {"type": "object"},
                        "respect_attention_budget": {"type": "boolean"},
                    },
                },
            },
            "required": ["event_type_id"],
        },
    },
    {
        "name": "create_superposition",
        "description": "v3.3 (Aether 2050): hold up to 5 candidate futures under one superposition and collapse later before observe_before.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_type_id": {"type": "string"},
                "candidates": {"type": "array", "items": {"type": "string"}},
                "duration_minutes": {"type": "integer"},
                "observe_before": {"type": "string"},
                "collapse_policy": {"type": "string", "enum": ["manual", "auto_best", "release"]},
                "label": {"type": "string"},
            },
            "required": ["event_type_id", "candidates"],
        },
    },
]


def _rpc(result=None, *, error=None, id=None):
    body = {"jsonrpc": "2.0"}
    if error is not None:
        body["error"] = error
    else:
        body["result"] = result
    if id is not None:
        body["id"] = id
    return body


def _tool_text(payload, *, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": jsonlib.dumps(payload, default=str)}],
        "isError": is_error,
    }


def _rpc_error(code: int, message: str, id=None) -> JsonResponse:
    return JsonResponse(_rpc(error={"code": code, "message": message}, id=id), status=200)


def _connector_for_token_param(raw_token: str) -> McpConnector | None:
    """Resolve the SSE ?token= query parameter to an active connector via a
    constant-time hash comparison (no timing leak, no token logging)."""
    if not raw_token:
        return None
    prefix = raw_token.split(".", 1)[0]
    for row in McpConnector.objects.filter(token_prefix=prefix, status="active")[:5]:
        if constant_time_eq(row.token_hash, hash_token(raw_token)):
            return row
    return None


@csrf_exempt
def mcp_endpoint(request):
    """Streamable-HTTP transport: POST JSON-RPC; GET opens the SSE channel.

    GET requires a connector credential: either the Authorization bearer token
    or, because EventSource clients cannot set headers, `?token=<connector
    token>` — compared in constant time against the stored token hash. The
    token value is never written to logs or the response."""
    if request.method == "OPTIONS":
        resp = HttpResponse(status=204)
        return mcp_cors_headers(resp)
    if request.method == "GET":
        # Minimal SSE channel: announces the POST endpoint (MCP streamable-http spec).
        try:
            ctx = resolve_dev_context(request)
        except DevAuthError:
            ctx = None
        connector = None
        if ctx is not None and ctx.actor == "connector" and ctx.connector_row is not None:
            connector = ctx.connector_row
        else:
            connector = _connector_for_token_param(request.GET.get("token") or "")
        if connector is None or connector.status != "active":
            return mcp_cors_headers(JsonResponse(
                {"error": "unauthorized", "message": "An active connector token is required (Authorization header or ?token=)."},
                status=401))
        resp = HttpResponse(content_type="text/event-stream")
        resp["Cache-Control"] = "no-cache"
        resp.write("event: endpoint\ndata: /api/v1/dev/mcp\n\n")
        return mcp_cors_headers(resp)

    if request.method != "POST":
        return mcp_cors_headers(JsonResponse({"error": "method_not_allowed"}, status=405))

    try:
        ctx = resolve_dev_context(request)
    except DevAuthError as exc:
        return JsonResponse(exc.payload, status=401)
    if ctx.actor != "connector":
        return JsonResponse({"error": {"code": "forbidden",
                                       "message": "MCP requires a connector token (amcp_)."}}, status=403)
    if ctx.connector_row is None or ctx.connector_row.status != "active":
        return JsonResponse({"error": {"code": "connector_revoked",
                                       "message": "This connector has been revoked by the business."}}, status=403)
    # keep the raw credential for internal tool dispatch (proxy requests re-auth)
    request._connector_raw_token = _bearer_raw(request)  # noqa: SLF001
    request.dev_ctx = ctx

    try:
        message = jsonlib.loads(request.body.decode() or "{}")
    except Exception:
        return mcp_cors_headers(_rpc_error(-32700, "Parse error", None))

    batch = message if isinstance(message, list) else [message]
    out = []
    for msg in batch:
        resp = _handle_message(request, ctx, msg)
        if resp is not None:
            out.append(resp)
    if not out:
        return mcp_cors_headers(HttpResponse(status=202))  # notifications only — no body
    if len(out) == 1:
        return mcp_cors_headers(JsonResponse(out[0]))
    return mcp_cors_headers(JsonResponse(out, safe=False))


def _handle_message(request, ctx, msg: dict):
    if not isinstance(msg, dict):
        return _rpc_error(-32600, "Invalid Request", None)
    method = msg.get("method") or ""
    mid = msg.get("id")
    is_notification = "id" not in msg

    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": True}, "resources": {}, "prompts": {}},
            "serverInfo": SERVER_INFO,
            "instructions": "Use list_event_types then check_availability; create_booking requires "
                            "attendee_email. Respect confirmation_required errors.",
        }
        return None if is_notification else _rpc(result=result, id=mid)
    if method == "notifications/initialized":
        return None
    if method == "ping":
        return None if is_notification else _rpc(result={}, id=mid)
    if method == "tools/list":
        return None if is_notification else _rpc(result={"tools": TOOLS}, id=mid)
    if method == "tools/call":
        if is_notification:
            return None
        params = msg.get("params") or {}
        name = params.get("name") or ""
        args = params.get("arguments") or {}
        try:
            result = _call_tool(request, ctx, name, args)
        except Exception as exc:  # noqa: BLE001
            result = _tool_text({"error": "tool_execution_failed", "message": str(exc)[:300]}, is_error=True)
        return _rpc(result=result, id=mid)
    if method.startswith("resources/"):
        return _rpc_error(-32601, f"Method not implemented: {method}", mid)
    return _rpc_error(-32601, f"Method not found: {method}", mid)


def _call_tool(request, ctx, name: str, args: dict) -> dict:
    from apps.devplatform.api_resources import (
        event_types_list,
        nl_slots,
        slots_query,
        booking_cancel,
        booking_create,
        booking_reschedule,
    )
    from apps.devplatform.webhooks_v2 import emit_event

    record_mcp_action(ctx, f"tool:{name}", payload={k: v for k, v in args.items() if k != "attendee_email"})

    if name == "list_event_types":
        rf_req = _proxy_request(request, "/api/v1/dev/event-types")
        result = event_types_list(rf_req)
        return _tool_text(jsonlib.loads(result.content))

    if name in ("check_availability", "find_slots"):
        rf_req = _proxy_request(request, "/api/v1/dev/slots", data=args)
        if name == "check_availability":
            result = slots_query(rf_req)
        else:
            result = nl_slots(rf_req)
        return _tool_text(jsonlib.loads(result.content))

    if name == "create_booking":
        # confirmation policy: first call buffers the intent and returns a token;
        # the retry carries confirmation_token which consumes the buffered intent.
        if connector_confirmation_required(ctx) and not args.get("confirmation_token"):
            from apps.devplatform.mcp_flow import issue_confirmation_token

            intent_token = issue_confirmation_token(ctx, {
                "event_type_id": args.get("event_type_id"),
                "start": args.get("start"),
                "attendee": {"name": args.get("attendee_name") or "",
                             "email": args.get("attendee_email") or ""},
                "answers": args.get("answers") or {},
            })
            return _tool_text({
                "error": "confirmation_required",
                "message": "This connector requires explicit confirmation before booking. "
                           "Ask the human to confirm, then retry with the returned token.",
                "confirmation_required": True,
                "confirmation_token": intent_token,
                "expires_in_minutes": ctx.connector_row.confirmation_timeout_minutes,
            }, is_error=True)
        intent = None
        if args.get("confirmation_token"):
            intent = consume_confirmation_token(ctx, args["confirmation_token"])
            if intent is None:
                return _tool_text({"error": "invalid_confirmation_token"}, is_error=True)
        payload = {
            "event_type_id": args.get("event_type_id") or (intent or {}).get("event_type_id"),
            "start": args.get("start") or (intent or {}).get("start"),
            "attendee": {"name": args.get("attendee_name") or (intent or {}).get("attendee", {}).get("name", ""),
                         "email": args.get("attendee_email") or (intent or {}).get("attendee", {}).get("email", ""),
                         "timezone": args.get("attendee_timezone")},
            "answers": args.get("answers") or (intent or {}).get("answers") or {},
        }
        rf_req = _proxy_request(request, "/api/v1/dev/bookings", data=payload)
        if intent is not None:
            # the token was just consumed + merged here; booking_create must not
            # re-require a confirmation token for this dispatch
            rf_req._confirmation_prevalidated = True
        result = booking_create(rf_req)
        if result.status_code >= 400:
            payload = jsonlib.loads(result.content)
            err = payload.get("error") or {}
            if err.get("code") == "confirmation_required":
                # agent-friendly contract: token at the top level
                details = err.get("details") or {}
                return _tool_text({
                    "error": "confirmation_required",
                    "message": err.get("message", "Confirmation required before booking."),
                    "confirmation_token": details.get("confirmation_token"),
                    "expires_in_minutes": details.get("expires_in_minutes"),
                }, is_error=True)
            return _tool_text(payload, is_error=True)
        return _tool_text(jsonlib.loads(result.content))

    if name == "reschedule_booking":
        rf_req = _proxy_request(request, f"/api/v1/dev/bookings/{args.get('booking_id')}/reschedule",
                                data={"start": args.get("new_start")})
        result = booking_reschedule(rf_req, args.get("booking_id"))
        if result.status_code >= 400:
            return _tool_text(jsonlib.loads(result.content), is_error=True)
        return _tool_text(jsonlib.loads(result.content))

    if name == "cancel_booking":
        rf_req = _proxy_request(request, f"/api/v1/dev/bookings/{args.get('booking_id')}/cancel",
                                data={"reason": args.get("reason") or "cancelled by agent"})
        result = booking_cancel(rf_req, args.get("booking_id"))
        if result.status_code >= 400:
            return _tool_text(jsonlib.loads(result.content), is_error=True)
        return _tool_text(jsonlib.loads(result.content))

    if name == "request_handoff":
        emit_event(ctx.org, "handoff.requested", {
            "connector_id": ctx.connector_id,
            "connector_name": ctx.connector_row.name,
            "contact": {"name": args.get("contact_name"), "email": args.get("contact_email"),
                        "phone": args.get("contact_phone")},
            "note": args.get("note") or "",
        }, mode=ctx.mode)
        return _tool_text({"handed_off": True, "contact_email": args.get("contact_email")})

    if name == "propose_intent":
        from apps.aether2050 import api_2050 as a2050

        try:
            return _tool_text(a2050.mcp_propose_intent(ctx, args, request=request))
        except a2050.DevApiError as exc:
            return _tool_text(exc.payload, is_error=True)

    if name == "create_superposition":
        from apps.aether2050 import api_2050 as a2050

        try:
            return _tool_text(a2050.mcp_create_superposition(ctx, args, request=request))
        except a2050.DevApiError as exc:
            return _tool_text(exc.payload, is_error=True)

    return _tool_text({"error": "unknown_tool", "tool": name}, is_error=True)


def _proxy_request(original_request, path: str, data: dict | None = None):
    """Re-dispatch the original credentials into an internal view function."""
    from django.test import RequestFactory

    factory = RequestFactory()
    method = "POST" if data is not None else "GET"
    kwargs = {}
    if method == "POST":
        kwargs["data"] = jsonlib.dumps(data or {})
        kwargs["content_type"] = "application/json"
    req = factory.generic(method, path, **kwargs)
    req.META["HTTP_AUTHORIZATION"] = original_request.META.get("HTTP_AUTHORIZATION", "")
    req.META["HTTP_X_API_KEY"] = original_request.META.get("HTTP_X_API_KEY", "")
    req.META["REMOTE_ADDR"] = original_request.META.get("REMOTE_ADDR", "")
    req.dev_ctx = original_request.dev_ctx
    req.json = data or {}
    req.expand = []
    req.idempotency_key = None
    return req


# The RFC-recommended cross-origin headers for browser-based MCP clients.
def mcp_cors_headers(response: HttpResponse) -> HttpResponse:
    response["Access-Control-Allow-Origin"] = "*"
    response["Access-Control-Allow-Headers"] = "Authorization, Content-Type, MCP-Session-Id"
    response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response
