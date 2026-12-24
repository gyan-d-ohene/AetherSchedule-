"""AetherSchedule Developer API — official Python SDK.

Zero dependencies beyond httpx. Full coverage of the /api/v1/dev surface:

    from aether_sdk import Aether

    aether = Aether(secret_key="sk_test_ab12cd34.deadbeef", base_url="http://localhost:8000")

    me = aether.me()
    slots = aether.slots(event_type_id, days=7)
    booking = aether.create_booking(event_type_id, start, name="Ada", email="ada@example.com")
    aether.reschedule_booking(booking["id"], new_start)
    aether.cancel_booking(booking["id"], reason="schedule conflict")

    # Natural language
    aether.nl_slots(event_type_id, "next Tuesday afternoon")

    # MCP server handshake (for agent authors)
    tools = aether.mcp_call("tools/list")

Idempotency: mutating calls accept idempotency_key=... or auto-generate one.
Test mode: sk_test_ keys isolate all mutations in the sandbox automatically.
"""
from __future__ import annotations

import base64
import hashlib
import json as _json
import secrets as _secrets
import time as _time
import uuid as _uuid
from typing import Any, Iterator

import httpx

__version__ = "4.0.0"
API_VERSION = "2026-12-01"


class AetherError(Exception):
    def __init__(self, status: int, code: str, message: str, details: Any = None):
        self.status = status
        self.code = code
        self.message = message
        self.details = details
        super().__init__(f"[{status}] {code}: {message}")


class Aether:
    def __init__(self, secret_key: str, base_url: str = "http://localhost:8000",
                 *, timeout: float = 20.0, max_retries: int = 2, api_version: str | None = None):
        if not secret_key:
            raise ValueError("secret_key required (sk_live_... / sk_test_... / amcp_... / aoat_...)")
        self.secret_key = secret_key
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self._headers = {
            "Authorization": f"Bearer {secret_key}",
            "Aether-Version": api_version or API_VERSION,
            "User-Agent": f"aether-sdk-python/{__version__}",
        }
        self._client = httpx.Client(base_url=f"{self.base_url}/api/v1/dev",
                                    headers=self._headers, timeout=timeout)
        # Key formats match apps/devplatform/auth.py: secret keys are
        # sk_live_<hex>.<secret> / sk_test_<hex>.<secret> (publishable keys,
        # pk_live_/pk_test_*, cannot authenticate secret calls but still flag
        # the sandbox). Test-mode keys isolate mutations in the sandbox.
        self.test_mode = secret_key.startswith(("sk_test_", "pk_test_"))

    # ------------------------------------------------------------------ core

    def _request(self, method: str, path: str, *, params: dict | None = None,
                 body: dict | None = None, idempotent: bool = False,
                 idempotency_key: str | None = None) -> Any:
        url = path if path.startswith("/") else f"/{path}"
        headers = {}
        if idempotent and method.upper() == "POST":
            headers["Idempotency-Key"] = idempotency_key or f"sdk_{_uuid.uuid4().hex}"
        attempt = 0
        while True:
            resp = self._client.request(method, url, params=params, json=body, headers=headers)
            if resp.status_code in (429,) and attempt < self.max_retries:
                retry_after = float(resp.headers.get("Retry-After", "1"))
                _time.sleep(min(5.0, max(0.5, retry_after)))
                attempt += 1
                continue
            if resp.status_code >= 500 and attempt < self.max_retries:
                _time.sleep(0.5 * (2 ** attempt))
                attempt += 1
                continue
            break
        if resp.status_code >= 400:
            try:
                err = resp.json().get("error", {})
            except Exception:  # noqa: BLE001
                err = {}
            raise AetherError(resp.status_code, err.get("code", "internal_error"),
                              err.get("message", resp.text[:300]), err.get("details"))
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            return resp.json()
        except Exception:  # noqa: BLE001
            return {"raw": resp.text}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Aether":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ------------------------------------------------------------------ meta

    def me(self) -> dict:
        return self._request("GET", "/me")

    def meta(self) -> dict:
        return self._request("GET", "/meta")

    def openapi(self) -> dict:
        return self._request("GET", "/openapi.json")

    def error_codes(self) -> dict:
        return self._request("GET", "/error-codes")

    def event_schemas(self) -> dict:
        return self._request("GET", "/event-schemas")

    def status(self) -> dict:
        return self._request("GET", "/status")

    def timezones(self) -> dict:
        return self._request("GET", "/timezones")

    # ---------------------------------------------------------- event types

    def list_event_types(self, *, cursor: str | None = None, page_size: int = 50,
                         expand: str | None = None, fields: str | None = None) -> dict:
        params: dict[str, Any] = {"page_size": page_size}
        if cursor:
            params["cursor"] = cursor
        if expand:
            params["expand"] = expand
        if fields:
            params["fields"] = fields
        return self._request("GET", "/event-types", params=params)

    def iter_event_types(self, **kw) -> Iterator[dict]:
        while True:
            page = self.list_event_types(**kw)
            yield from page.get("items", [])
            if not page.get("next_cursor"):
                return
            kw["cursor"] = page["next_cursor"]

    def get_event_type(self, event_type_id: str) -> dict:
        return self._request("GET", f"/event-types/{event_type_id}")

    def create_event_type(self, name: str, *, duration_minutes: int = 30, **fields) -> dict:
        return self._request("POST", "/event-types", body={"name": name, "duration_minutes": duration_minutes, **fields},
                             idempotent=True)

    def update_event_type(self, event_type_id: str, **fields) -> dict:
        return self._request("POST", f"/event-types/{event_type_id}/update", body=fields)

    def delete_event_type(self, event_type_id: str) -> dict:
        return self._request("POST", f"/event-types/{event_type_id}/delete", body={})

    def add_question(self, event_type_id: str, label: str, *, type_: str = "text",
                     required: bool = False, options: list[str] | None = None) -> dict:
        return self._request("POST", f"/event-types/{event_type_id}/questions",
                             body={"label": label, "type": type_, "required": required, "options": options or []})

    # ---------------------------------------------------------- availability

    def availability(self, user_id: str | None = None) -> dict:
        params = {"user_id": user_id} if user_id else None
        return self._request("GET", "/availability", params=params)

    def update_availability(self, schedule_id: str, *, timezone: str | None = None,
                            rules: list[dict] | None = None, overrides: list[dict] | None = None) -> dict:
        body: dict[str, Any] = {}
        if timezone:
            body["timezone"] = timezone
        if rules is not None:
            body["rules"] = rules
        if overrides is not None:
            body["overrides"] = overrides
        return self._request("POST", f"/availability/{schedule_id}/update", body=body)

    def slots(self, event_type_id: str, *, from_: str | None = None, to: str | None = None,
              days: int | None = None, duration_minutes: int | None = None) -> dict:
        params: dict[str, Any] = {"event_type_id": event_type_id}
        if from_:
            params["from"] = from_
        if to:
            params["to"] = to
        if days:
            params["days"] = days
        if duration_minutes:
            params["duration_minutes"] = duration_minutes
        return self._request("GET", "/slots", params=params)

    def nl_slots(self, event_type_id: str, query: str, *, timezone: str | None = None) -> dict:
        body = {"query": query, "event_type_id": event_type_id}
        if timezone:
            body["timezone"] = timezone
        return self._request("POST", "/nl-slots", body=body)

    # ------------------------------------------------------------- bookings

    def list_bookings(self, *, status: str | None = None, event_type_id: str | None = None,
                      attendee_email: str | None = None, cursor: str | None = None,
                      page_size: int = 50, fields: str | None = None) -> dict:
        params: dict[str, Any] = {"page_size": page_size}
        if status:
            params["status"] = status
        if event_type_id:
            params["event_type_id"] = event_type_id
        if attendee_email:
            params["attendee_email"] = attendee_email
        if cursor:
            params["cursor"] = cursor
        if fields:
            params["fields"] = fields
        return self._request("GET", "/bookings", params=params)

    def get_booking(self, booking_id: str) -> dict:
        return self._request("GET", f"/bookings/{booking_id}")

    def create_booking(self, event_type_id: str, start: str, *, email: str, name: str = "",
                       timezone: str | None = None, duration_minutes: int | None = None,
                       answers: dict | None = None, idempotency_key: str | None = None) -> dict:
        attendee: dict[str, Any] = {"email": email, "name": name}
        if timezone:
            attendee["timezone"] = timezone
        body: dict[str, Any] = {"event_type_id": event_type_id, "start": start, "attendee": attendee}
        if duration_minutes:
            body["duration_minutes"] = duration_minutes
        if answers:
            body["answers"] = answers
        return self._request("POST", "/bookings/create", body=body, idempotent=True,
                             idempotency_key=idempotency_key)

    def reschedule_booking(self, booking_id: str, new_start: str, *, idempotency_key: str | None = None) -> dict:
        return self._request("POST", f"/bookings/{booking_id}/reschedule", body={"start": new_start},
                             idempotent=True, idempotency_key=idempotency_key)

    def cancel_booking(self, booking_id: str, *, reason: str | None = None,
                       idempotency_key: str | None = None) -> dict:
        return self._request("POST", f"/bookings/{booking_id}/cancel", body={"reason": reason},
                             idempotent=True, idempotency_key=idempotency_key)

    def booking_action(self, booking_id: str, action: str) -> dict:
        """action: approve | complete | no-show"""
        return self._request("POST", f"/bookings/{booking_id}/action/{action}", body={})

    def booking_seats(self, booking_id: str) -> dict:
        return self._request("GET", f"/bookings/{booking_id}/seats")

    def round_robin_preview(self, event_type_id: str) -> dict:
        return self._request("GET", "/round-robin", params={"event_type_id": event_type_id})

    # ---------------------------------------------------------- holds/links

    def create_hold(self, event_type_id: str, start: str, *, ttl_seconds: int = 300,
                    duration_minutes: int | None = None, idempotency_key: str | None = None) -> dict:
        body = {"event_type_id": event_type_id, "start": start, "ttl_seconds": ttl_seconds}
        if duration_minutes:
            body["duration_minutes"] = duration_minutes
        return self._request("POST", "/holds", body=body, idempotent=True, idempotency_key=idempotency_key)

    def release_hold(self, hold_id: str) -> dict:
        return self._request("POST", f"/holds/{hold_id}/release", body={})

    def list_holds(self, cursor: str | None = None) -> dict:
        return self._request("GET", "/holds", params={"cursor": cursor} if cursor else None)

    def create_scheduling_link(self, event_type_id: str, *, max_uses: int = 1,
                               expires_at: str | None = None, prefill: dict | None = None,
                               idempotency_key: str | None = None) -> dict:
        body: dict[str, Any] = {"event_type_id": event_type_id, "max_uses": max_uses}
        if expires_at:
            body["expires_at"] = expires_at
        if prefill:
            body["prefill"] = prefill
        return self._request("POST", "/scheduling-links", body=body, idempotent=True,
                             idempotency_key=idempotency_key)

    def list_scheduling_links(self, cursor: str | None = None) -> dict:
        return self._request("GET", "/scheduling-links", params={"cursor": cursor} if cursor else None)

    def delete_scheduling_link(self, link_id: str) -> dict:
        return self._request("POST", f"/scheduling-links/{link_id}/delete", body={})

    # -------------------------------------------------------------- waitlist

    def list_waitlist(self, event_type_id: str | None = None, status: str | None = None) -> dict:
        params = {k: v for k, v in {"event_type_id": event_type_id, "status": status}.items() if v}
        return self._request("GET", "/waitlist", params=params or None)

    def join_waitlist(self, event_type_id: str, email: str, *, name: str = "",
                      from_: str | None = None, to: str | None = None,
                      idempotency_key: str | None = None) -> dict:
        body: dict[str, Any] = {"event_type_id": event_type_id, "email": email, "name": name}
        if from_:
            body["from"] = from_
        if to:
            body["to"] = to
        return self._request("POST", "/waitlist/join", body=body, idempotent=True,
                             idempotency_key=idempotency_key)

    def promote_waitlist(self, entry_id: str, *, slot_start: str | None = None) -> dict:
        body = {"slot_start": slot_start} if slot_start else {}
        return self._request("POST", f"/waitlist/{entry_id}/promote", body=body)

    # ------------------------------------------------------- billing + usage

    def usage(self) -> dict:
        return self._request("GET", "/usage")

    def billing(self) -> dict:
        return self._request("GET", "/billing")

    def billing_preview(self, target_plan: str) -> dict:
        return self._request("POST", "/billing/preview", body={"target_plan": target_plan})

    def invoices(self) -> dict:
        return self._request("GET", "/billing/invoices")

    # ------------------------------------------------------------- payments

    def list_payments(self, status: str | None = None) -> dict:
        return self._request("GET", "/payments", params={"status": status} if status else None)

    def create_coupon(self, code: str, kind: str, value: int, *, currency: str | None = None,
                      max_redemptions: int = 0, expires_at: str | None = None,
                      idempotency_key: str | None = None) -> dict:
        body: dict[str, Any] = {"code": code, "kind": kind, "value": value,
                                "max_redemptions": max_redemptions}
        if currency:
            body["currency"] = currency
        if expires_at:
            body["expires_at"] = expires_at
        return self._request("POST", "/coupons", body=body, idempotent=True, idempotency_key=idempotency_key)

    def validate_coupon(self, code: str, amount_cents: int) -> dict:
        return self._request("POST", "/coupons/validate", body={"code": code, "amount_cents": amount_cents})

    # ---------------------------------------------------------------- batch

    def batch(self, operations: list[dict]) -> dict:
        return self._request("POST", "/batch", body={"operations": operations})

    # ------------------------------------------------------------------ mcp

    def mcp_call(self, method: str, params: dict | None = None, *, id_: int | None = None) -> dict:
        """Raw JSON-RPC call against the MCP endpoint (connector keys only)."""
        return self._request("POST", "/mcp",
                             body={"jsonrpc": "2.0", "id": id_ if id_ is not None else 1,
                                   "method": method, "params": params or {}})

    def mcp_tool(self, tool: str, arguments: dict) -> dict:
        result = self.mcp_call("tools/call", {"name": tool, "arguments": arguments})
        payload = result.get("result", result)
        try:
            text = payload["content"][0]["text"]
            return _json.loads(text)
        except Exception:  # noqa: BLE001
            return payload

    def mcp_list_tools(self) -> list[dict]:
        result = self.mcp_call("tools/list")
        return result.get("result", {}).get("tools", [])


# ---------------------------------------------------------------------------
# webhook signature verification helper
# ---------------------------------------------------------------------------


def verify_webhook(payload_body: bytes, signature_header: str, secret: str,
                   *, tolerance_seconds: int = 300) -> bool:
    """Verify `X-Aether-Signature: t=<unix>,v1=<hex>` envelopes.

    payload_body: the RAW request body bytes; secret: the webhook signing secret.
    """
    try:
        parts = dict(p.split("=", 1) for p in signature_header.split(","))
        ts = int(parts["t"])
        v1 = parts["v1"]
    except Exception:  # noqa: BLE001
        return False
    if abs(_time.time() - ts) > tolerance_seconds:
        return False
    expected = hmac_sha256(secret, f"{ts}.".encode() + payload_body)
    return hmac_compare(expected, v1)


def hmac_sha256(key: str, message: bytes) -> str:
    import hmac as _hmac

    return _hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def hmac_compare(a: str, b: str) -> bool:
    import hmac as _hmac

    return _hmac.compare_digest(a.encode(), b.encode())


# ---------------------------------------------------------------------------
# ALTCHA proof-of-work solver (mirrors the browser widget; used by the CLI)
# ---------------------------------------------------------------------------


def solve_altcha(challenge: dict) -> str:
    """Brute-force one ALTCHA challenge and return the base64 payload for
    POST /api/v1/sched/bookings flows (public booking pages)."""
    challenge_hex = challenge.get("challenge") or ""
    salt = challenge.get("salt") or ""
    maxnumber = int(challenge.get("maxnumber") or 250_000)
    for n in range(maxnumber + 1):
        if hashlib.sha256(f"{salt}{n}".encode()).hexdigest() == challenge_hex:
            payload = {"algorithm": challenge.get("algorithm", "SHA-256"),
                       "challenge": challenge_hex, "number": n, "salt": salt,
                       "signature": challenge.get("signature"), "maxnumber": maxnumber}
            return base64.b64encode(_json.dumps(payload).encode()).decode()
    raise AetherError(500, "unsolvable_challenge", "ALTCHA challenge could not be solved.")
