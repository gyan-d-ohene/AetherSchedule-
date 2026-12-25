"""Subscription gate middleware — 402 with upgrade path on AI surfaces.

Blocks ``/api/v1/ai/*`` and ``/api/v1/mobile/ai/*`` for callers whose
subscription does not cover AI (Directive 5). Every block carries the full
usage snapshot + upgrade/top-up links — the AI never silently fails
(Directive 6). ``GET /api/v1/ai/status`` is exempt so clients can render the
gated state explicitly instead of guessing.
"""
from __future__ import annotations

import logging

from django.http import JsonResponse

from apps.billing.usage import check_ai_access

log = logging.getLogger("aether.billing")

GATED_PREFIXES = ("/api/v1/ai/", "/api/v1/mobile/ai/")
STATUS_EXEMPT = "/api/v1/ai/status"


class SubscriptionGateMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path or ""
        if path.startswith(GATED_PREFIXES) and not (path == STATUS_EXEMPT and request.method == "GET"):
            verdict = self._verdict(request)
            if not verdict["allowed"]:
                usage = verdict["usage"]
                payload = {
                    "error": {
                        "code": verdict["code"],
                        "message": self._message(verdict),
                        "details": {
                            "warning_level": verdict["warning"],
                            "tier": usage.get("tier"),
                            "used_tokens": usage.get("used_tokens"),
                            "tokens_month": usage.get("tokens_month"),
                            "remaining_tokens": usage.get("remaining_tokens"),
                            "used_pct": usage.get("used_pct"),
                            "credits_remaining": usage.get("credits_remaining"),
                            "projected_exhaustion": usage.get("projected_exhaustion"),
                            "upgrade_url": usage.get("upgrade_url"),
                            "topup_url": usage.get("topup_url"),
                        },
                    }
                }
                resp = JsonResponse(payload, status=402)
                resp["X-AI-Gate"] = verdict["code"]
                return resp
        return self.get_response(request)

    def _verdict(self, request) -> dict:
        # resolve the JWT user here (view auth runs later); anonymous traffic
        # passes through so the view layer returns the canonical 401
        try:
            from core.auth import resolve_auth

            ctx = resolve_auth(request)
        except Exception:  # noqa: BLE001
            return {"allowed": True, "code": "ok", "warning": "none", "usage": {}}
        if ctx is None or ctx.kind != "user":
            return {"allowed": True, "code": "ok", "warning": "none", "usage": {}}
        from apps.accounts.models import User

        user = User.objects.filter(id=ctx.user_id, is_active=True).first()
        if user is None:
            return {"allowed": True, "code": "ok", "warning": "none", "usage": {}}
        if user.is_platform_admin:
            return {"allowed": True, "code": "ok", "warning": "none", "usage": {}}
        try:
            return check_ai_access(user)
        except Exception:  # noqa: BLE001 — fail CLOSED on gate errors (revenue protection)
            log.exception("ai gate failed open-check; blocking")
            return {"allowed": False, "code": "ai_limit_reached", "warning": "blocked",
                    "usage": {"upgrade_url": "/pricing", "topup_url": "/pricing?topup=1"}}

    @staticmethod
    def _message(verdict: dict) -> str:
        code = verdict["code"]
        if code == "business_account_required":
            return ("The AI assistant is a business feature. Verify your business "
                    "account on the web, then pick a plan to unlock it.")
        if code == "subscription_required":
            return ("Your current plan doesn't include the AI assistant. "
                    "Upgrade to Growth ($29/mo) or Dominance ($199/mo) to unlock it.")
        usage = verdict.get("usage") or {}
        remaining = usage.get("remaining_tokens")
        if verdict.get("warning") == "orange" and usage.get("credits_remaining"):
            return ("You're over your monthly AI allowance — running on purchased "
                    "credits. Buy more credits or upgrade for a bigger allowance.")
        return (f"You've used 100% of this month's AI allowance. "
                f"Remaining tokens: {remaining}. Upgrade your plan or purchase a "
                "top-up ($0.05 per 1k requests) to continue.")
