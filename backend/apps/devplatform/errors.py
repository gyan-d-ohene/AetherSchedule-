"""Machine-readable error dictionary.

Every developer-facing 4xx/5xx carries a stable `error.code`. This dictionary
is served at GET /api/v1/dev/error-codes (feature 55) with remediation steps,
so agents and SDKs can self-correct from a single lookup.
"""
from __future__ import annotations

ERROR_CODES: dict[str, dict] = {
    "unauthorized": {"http": 401, "message": "Authentication required.",
                     "remediation": "Send Authorization: Bearer <secret key> or X-API-Key. Keys are created at /dashboard/developers."},
    "invalid_api_key": {"http": 401, "message": "The API key provided does not exist or was revoked.",
                        "remediation": "Check the key prefix (sk_live_/sk_test_), create a new key if revoked, and never send publishable keys as Bearer credentials."},
    "key_expired": {"http": 401, "message": "This API key has expired.",
                    "remediation": "Create a new key or rotate: POST /api/v1/dev/keys/{id}/rotate."},
    "key_mode_mismatch": {"http": 401, "message": "Publishable keys cannot authenticate secret operations.",
                          "remediation": "Use sk_live_/sk_test_ secret keys for API calls; publishable (pk_) keys are for booking-page widgets only."},
    "ip_not_allowed": {"http": 403, "message": "Caller IP is not on the key's allowlist.",
                       "remediation": "Add the caller IP/CIDR to the key allowlist (PUT /api/v1/dev/keys/{id} ip_allowlist) or disable the allowlist."},
    "forbidden": {"http": 403, "message": "You do not have access to this resource.",
                  "remediation": "Verify the key belongs to the target org and has the required scope."},
    "scope_required": {"http": 403, "message": "The key/token lacks a required scope.",
                       "remediation": "Recreate or rotate the key with the missing scope; scope names are listed in the error details."},
    "entitlement_required": {"http": 403, "message": "This feature is not enabled for the current access profile or deployment.",
                             "remediation": "Check error.details.feature and the active deployment configuration; contact the deployment operator if the feature is required."},
    "test_mode_readonly": {"http": 403, "message": "This live-mode resource cannot be mutated by a test key.",
                           "remediation": "Use sandbox resources with sk_test_ keys, or switch to sk_live_ for production writes."},
    "not_found": {"http": 404, "message": "Resource not found.",
                  "remediation": "Check IDs; list endpoints return cursor pages — the id may belong to another org/mode."},
    "method_not_allowed": {"http": 405, "message": "HTTP method not supported on this route.",
                           "remediation": "See the OpenAPI spec: GET /api/v1/dev/openapi.json."},
    "invalid_body": {"http": 400, "message": "Request body must be a JSON object.",
                     "remediation": "Send Content-Type: application/json with a JSON object body."},
    "missing_field": {"http": 400, "message": "A required field is missing.",
                      "remediation": "details.field names the missing property."},
    "invalid_field": {"http": 400, "message": "A field has an invalid value or type.",
                      "remediation": "details.field and details.hint describe the expected shape."},
    "invalid_timezone": {"http": 400, "message": "Unknown timezone identifier.",
                         "remediation": "Use IANA names from GET /api/v1/dev/timezones (e.g. Africa/Accra)."},
    "slot_unavailable": {"http": 409, "message": "The requested slot is no longer available.",
                         "remediation": "Re-fetch availability, optionally place a hold first (POST /api/v1/dev/holds), then book."},
    "conflict": {"http": 409, "message": "The request conflicts with existing state.",
                 "remediation": "Re-read the resource and retry; for bookings use the booking's reschedule/cancel endpoints instead of re-creating."},
    "idempotency_conflict": {"http": 409, "message": "This Idempotency-Key was used with a different request body.",
                             "remediation": "Reuse the same body for retries, or generate a fresh Idempotency-Key."},
    "quota_exceeded": {"http": 429, "message": "The configured API usage quota has been reached.",
                       "remediation": "Review the quota and enforcement mode in the response details; contact the deployment operator if the configured limit needs to change."},
    "rate_limited": {"http": 429, "message": "Rate limit exceeded.",
                     "remediation": "Respect the X-RateLimit-Reset header and use exponential backoff with jitter. Ask the deployment operator to review the configured limits if sustained capacity is required."},
    "engine_unavailable": {"http": 502, "message": "Scheduling engine temporarily unreachable.",
                           "remediation": "Retry with exponential backoff; status is published at GET /api/v1/dev/status."},
    "deprecation_sunset": {"http": 410, "message": "This API version has been sunset.",
                           "remediation": "Migrate to the current version (see Deprecation-Sunset and Sunset headers on every response)."},
    "batch_too_large": {"http": 400, "message": "Batch exceeded the configured operation limit.",
                        "remediation": "Split the batch; the effective operation limit is available from GET /api/v1/dev/meta."},
    "connector_revoked": {"http": 403, "message": "This MCP/AI connector has been revoked.",
                          "remediation": "The business disabled the connector (kill switch); request a new connector token."},
    "confirmation_required": {"http": 428, "message": "Connector policy requires explicit confirmation before booking.",
                              "remediation": "Ask the human to confirm, then retry with confirmation_token."},
    "quiet_hours": {"http": 422, "message": "Requested time falls inside the org's quiet hours policy.",
                    "remediation": "Pick a slot outside quiet_hours (returned in details)."},
    # --- v3.3 Aether 2050 (AI-proof layer) ---
    "agent_frozen": {"http": 423, "message": "The org has issued a freeze; agent writes are suspended.",
                      "remediation": "Axiom A8: do not retry around a freeze. Wait for freeze.lifted or the freeze expiry, then resume."},
    "standing_order_rejected": {"http": 403, "message": "The 2050 guard pipeline rejected this booking.",
                                 "remediation": "error.details.reasons explains which rule bit (standing order, human_only slot, trust tier, agent quota). Dry-run first: POST /api/v1/dev/standing-orders/evaluate."},
    "consent_required": {"http": 428, "message": "A standing order requires explicit human consent for this action.",
                          "remediation": "Surface 428 to your human, obtain consent, then retry with the consent context. Do not loop."},
    "attention_budget_exceeded": {"http": 422, "message": "The booking would exceed the protected human's attention budget.",
                                   "remediation": "Axiom A1: humans outrank agents. Propose a different window or lower the day's load; GET /api/v1/dev/attention-budgets shows the caps."},
    "escrow_insufficient": {"http": 402, "message": "The agent wallet cannot cover the required deposit.",
                             "remediation": "Top up first: POST /api/v1/dev/wallet/topup. Axiom A3: value moves only through escrow."},
    "intent_unresolvable": {"http": 422, "message": "The intent solver found no bookable option in the window.",
                             "remediation": "Widen window_start/window_end, drop hard constraints, or check attention budgets and access policies."},
    "superposition_expired": {"http": 409, "message": "The superposition hold is no longer open.",
                               "remediation": "observe_before passed or the hold was collapsed/released. Open a new superposition with fresh candidates."},
    "negotiation_not_open": {"http": 409, "message": "The negotiation is not in an actionable state.",
                              "remediation": "Only open/countered negotiations can counter or accept; expired negotiations need a fresh round."},
    "lottery_closed": {"http": 409, "message": "The lottery round is not collecting entries.",
                        "remediation": "Check status at GET /api/v1/dev/lotteries/{id}; create a new round for the next scarce slot."},
    "trust_insufficient": {"http": 403, "message": "The agent's trust tier is below the requirement.",
                            "remediation": "Accumulate completed bookings (trust events raise the score) or ask the org to lower min_trust_tier on the access policy."},
    "internal_error": {"http": 500, "message": "Internal server error.",
                       "remediation": "Retry with backoff; if persistent check GET /api/v1/dev/status and contact support with the X-Request-ID."},
}


def error_payload(code: str, message: str | None = None, details=None) -> dict:
    entry = ERROR_CODES.get(code) or {"http": 500, "message": message or "Internal error."}
    doc = {"code": code, "message": message or entry["message"]}
    if details is not None:
        doc["details"] = details
    doc["docs"] = f"/api/v1/dev/error-codes#{code}"
    return {"error": doc}


def http_for(code: str) -> int:
    return (ERROR_CODES.get(code) or {}).get("http", 500)
