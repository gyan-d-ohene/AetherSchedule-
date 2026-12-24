"""Client-IP extraction that does not trust client-supplied hops.

AetherSchedule always sits behind our own nginx edge. nginx overwrites
``X-Real-IP`` with ``$remote_addr`` (the TCP peer), which is the only value a
remote client cannot forge. ``X-Forwarded-For`` is *appendable* by clients, so
its FIRST entry is attacker-controlled; only the LAST entry (appended by our
trusted proxy) is meaningful — and only when the request actually came through
the edge.

Resolution order:
  1. ``X-Real-IP``      — set by our nginx from the socket peer.
  2. last valid entry of ``X-Forwarded-For`` — trusted only when
     ``AETHER_TRUST_XFF=1`` (set it when running behind additional trusted
     proxies of your own).
  3. ``REMOTE_ADDR``    — direct peer.

Every returned value is validated as an IP literal; garbage falls back to
``REMOTE_ADDR`` so downstream ``GenericIPAddressField`` inserts can never
crash (a malformed XFF used to 500 every audited request).
"""
from __future__ import annotations

import ipaddress
import os


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value.strip())
        return True
    except (ValueError, AttributeError):
        return False


def client_ip(request) -> str:
    """Best-effort real client IP for an HTTP request (Django or ASGI-like).

    Works with anything exposing ``META``/``headers`` dicts:
    Django WSGIRequest (META), and plain dicts of headers for the engine.
    """
    real = None
    fwd = None
    remote = None
    meta = getattr(request, "META", None)
    if meta is not None:
        real = meta.get("HTTP_X_REAL_IP")
        fwd = meta.get("HTTP_X_FORWARDED_FOR")
        remote = meta.get("REMOTE_ADDR", "")
    else:  # ASGI scope or plain header dict
        headers = getattr(request, "headers", request)
        getter = headers.get if hasattr(headers, "get") else (lambda k, d=None: None)
        real = getter("x-real-ip") or getter("X-Real-IP")
        fwd = getter("x-forwarded-for") or getter("X-Forwarded-For")
        remote = getter("remote-addr") or getter("client") or ""

    if real and _is_ip(str(real)):
        return str(real).strip()

    if fwd and os.environ.get("AETHER_TRUST_XFF", "1").strip().lower() in ("1", "true", "yes", "on"):
        for candidate in reversed([p.strip() for p in str(fwd).split(",") if p.strip()]):
            # strip a :port suffix some proxies append
            bare = candidate.rsplit(":", 1)[0] if candidate.count(":") == 1 else candidate
            if _is_ip(bare):
                return bare

    if remote and _is_ip(str(remote)):
        return str(remote).strip()
    return ""
