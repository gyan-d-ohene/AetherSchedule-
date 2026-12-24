"""Server-side ALTCHA proof-of-work helper for trusted API flows.

Engine booking creation requires a solved ALTCHA challenge (anti-bot for the
public booking page). API-key/connector traffic is authenticated, but the
engine's contract is uniform — so the developer platform solves the challenge
server-side (fetch challenge from our own auth endpoint, brute-force the
number, package the payload) before proxying to the engine. The engine still
verifies the HMAC signature, freshness window and solution — trust is never
weakened; we simply do the (cheap) work a browser would.

The SDKs/CLI implement the exact same solver client-side.
"""
from __future__ import annotations

import base64
import hashlib
import json

from core.engine_client import ENGINE_URL

import httpx


def solve_number(challenge: str, salt: str, maxnumber: int) -> int:
    """Brute-force sha256(salt + number) == challenge. 250k sha256s < 1s."""
    target = challenge
    for n in range(0, max(maxnumber, 1) + 1):
        if hashlib.sha256(f"{salt}{n}".encode()).hexdigest() == target:
            return n
    raise ValueError("unsolvable challenge")


def solve_challenge(challenge: dict) -> str:
    number = solve_number(str(challenge.get("challenge")), str(challenge.get("salt")),
                          int(challenge.get("maxnumber") or 250_000))
    payload = {
        "algorithm": challenge.get("algorithm", "SHA-256"),
        "challenge": challenge["challenge"],
        "number": number,
        "salt": challenge["salt"],
        "signature": challenge["signature"],
        "maxnumber": int(challenge.get("maxnumber") or 250_000),
    }
    return base64.b64encode(json.dumps(payload).encode()).decode()


def fetch_and_solve(engine_base_url: str | None = None) -> str:
    """Pull one challenge from the public auth captcha endpoint and solve it."""
    base = (engine_base_url or "").rstrip("/") or None
    if base:
        resp = httpx.get(f"{base}/api/v1/auth/captcha/challenge", timeout=10.0)
        resp.raise_for_status()
        challenge = resp.json()
        return solve_challenge(challenge)
    # Django-side challenge endpoint (same algorithm, same verification in engine)
    from aether_shared.altcha import issue_challenge, solve_challenge as _solve  # noqa: F401

    challenge = issue_challenge()
    return solve_challenge(challenge)


def altcha_payload_for_engine() -> str:
    """Solved ALTCHA string for engine booking calls. The challenge must come
    from the SAME verification domain the engine trusts (its HMAC secret is
    shared with Django via SECRET_KEY), so issuing locally is valid."""
    from aether_shared.altcha import issue_challenge

    return solve_challenge(issue_challenge())
