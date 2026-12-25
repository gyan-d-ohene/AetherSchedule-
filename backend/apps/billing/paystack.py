"""Paystack client — subscriptions, AI credit top-ups, connector payouts.

One of the platform's FOUR external APIs (lean stack, Directive 8):
Paystack handles subscriptions, connector sales, developer payouts and AI
top-ups. The secret key NEVER comes from .env — it is stored encrypted in
the RuntimeConfig store and managed from the administrator panel
(Configuration → Billing), read at call time.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging

from django.conf import settings

from core.api import ApiError

log = logging.getLogger("aether.paystack")

BASE_URL = "https://api.paystack.co"


def secret_key() -> str:
    try:
        from aether_shared import runtime_config

        return (runtime_config.get_secret("PAYSTACK_SECRET_KEY", "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def is_configured() -> bool:
    return bool(secret_key())


def _headers() -> dict:
    key = secret_key()
    if not key:
        raise ApiError(503, "paystack_unconfigured",
                       "Payments are not configured: set PAYSTACK_SECRET_KEY in the "
                       "administrator panel (Configuration → Billing).")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _request(method: str, path: str, payload: dict | None = None) -> dict:
    import httpx

    try:
        resp = httpx.request(method, f"{BASE_URL}{path}", json=payload,
                             headers=_headers(), timeout=30)
    except Exception as exc:  # noqa: BLE001
        log.warning("paystack unreachable: %s", exc)
        raise ApiError(502, "paystack_unreachable",
                       "Payment provider is not responding. Try again shortly.") from exc
    data = resp.json() if resp.content else {}
    if resp.status_code >= 400 or data.get("status") is False:
        log.warning("paystack error %s: %s", resp.status_code, str(data)[:300])
        raise ApiError(502, "paystack_error",
                       str(data.get("message") or f"Paystack error {resp.status_code}"))
    return data.get("data", data) if isinstance(data, dict) else data


# --------------------------------------------------------------------------------------
# transactions (subscriptions + top-ups)
# --------------------------------------------------------------------------------------

def initialize_transaction(*, email: str, amount_kobo: int, reference: str,
                           metadata: dict | None = None, callback_url: str = "") -> dict:
    """Hosted checkout. Returns {"authorization_url", "access_code", "reference"}."""
    body = {"email": email, "amount": int(amount_kobo), "reference": reference,
            "currency": "USD", "metadata": metadata or {}}
    if callback_url:
        body["callback_url"] = callback_url
    return _request("POST", "/transaction/initialize", body)


def verify_transaction(reference: str) -> dict:
    """Verify a reference → {"status": "success", "amount", "metadata", ...}."""
    return _request("GET", f"/transaction/verify/{reference}")


def create_customer(email: str, name: str = "") -> dict:
    body: dict = {"email": email}
    if name:
        body["first_name"] = name[:60]
    return _request("POST", "/customer", body)


# --------------------------------------------------------------------------------------
# transfers (developer payouts — 30-day escrow releases)
# --------------------------------------------------------------------------------------

def create_transfer(*, amount_kobo: int, recipient_code: str, reason: str,
                    reference: str) -> dict:
    """Move escrowed connector revenue to a developer's transfer recipient."""
    return _request("POST", "/transfer", {
        "source": "balance", "amount": int(amount_kobo),
        "recipient": recipient_code, "reason": reason[:120], "reference": reference,
        "currency": "USD",
    })


def create_transfer_recipient(*, name: str, account_number: str, bank_code: str) -> dict:
    return _request("POST", "/transferrecipient", {
        "type": "nuban", "name": name, "account_number": account_number,
        "bank_code": bank_code, "currency": "USD",
    })


# --------------------------------------------------------------------------------------
# webhook signature verification (HMAC SHA512)
# --------------------------------------------------------------------------------------

def verify_webhook_signature(raw_body: bytes, signature: str) -> bool:
    key = secret_key()
    if not key or not signature:
        return False
    expected = hmac.new(key.encode(), raw_body, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, signature)


def parse_webhook(raw_body: bytes, signature: str) -> dict:
    if not verify_webhook_signature(raw_body, signature):
        raise ApiError(400, "invalid_signature", "Webhook signature verification failed.")
    try:
        return json.loads(raw_body.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ApiError(400, "invalid_payload", "Webhook body is not valid JSON.") from exc


def new_reference(prefix: str) -> str:
    import uuid

    return f"{prefix}_{uuid.uuid4().hex[:20]}"
