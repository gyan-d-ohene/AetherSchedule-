"""Operator AI — Aether local-model chat with tool-calling, autonomous mode, approvals.

The copilot runs on the platform's OWN open-weight model served locally
(Ollama-compatible endpoint, configured via AETHER_AI_BASE_URL in the platform
administrator panel). There is no external AI provider and no AI API key.

Security model:
  * Read tools run inline — they only query the same aggregates the console
    screens use, never raw secret columns.
  * Mutating tools NEVER run directly: the model returns a proposal which is
    persisted as a ControlAiAction row. In autonomous mode actions with
    risk <= ai_auto_approve_max_risk execute immediately (still audited with
    proposed_by="ai", decided_by="auto"); anything riskier queues for an
    operator to approve/reject in the console (re-auth required for risk>=2).
  * Every chat turn and every executed action lands in the audit log.
"""
from __future__ import annotations

import json

from django.conf import settings

from aether_shared.utils import utcnow

from core.api import ApiError

MAX_TOOL_ROUNDS = 6
MAX_TOOL_RESULT_CHARS = 6000

# --------------------------------------------------------------------------------------
# tools available to the model
# --------------------------------------------------------------------------------------

READ_TOOLS = [
    {"name": "platform_overview", "description": "Platform-wide KPIs: users, orgs, bookings, MRR, security events, system health.", "args": {}},
    {"name": "query_users", "description": "Search users. Returns id, email, name, status, 2FA, admin flag.", "args": {"q": "email or name substring (optional)", "status": "active|suspended (optional)", "limit": "1-20 (default 10)"}},
    {"name": "query_orgs", "description": "Search organizations. Returns id, name, slug, plan, status, created.", "args": {"q": "name/slug substring (optional)", "status": "active|suspended (optional)", "plan": "plan slug (optional)", "limit": "1-20 (default 10)"}},
    {"name": "query_bookings", "description": "Recent bookings with org, attendee, start time and status.", "args": {"org": "org slug (optional)", "status": "booking status filter (optional)", "limit": "1-20 (default 10)"}},
    {"name": "org_entitlements", "description": "Plan limits and usage for one organization (event types, members, features).", "args": {"org": "org slug (required)"}},
    {"name": "query_audit", "description": "Recent audit-log entries, newest first.", "args": {"action": "audit action filter, e.g. ctl.login (optional)", "limit": "1-20 (default 10)"}},
    {"name": "query_security_events", "description": "Recent security events (failed logins, lockouts, rate limits).", "args": {"limit": "1-20 (default 10)"}},
    {"name": "system_health", "description": "Database/Redis/Celery/engine health plus queue depth.", "args": {}},
    {"name": "query_payments", "description": "Recent payment records (manual billing ledger).", "args": {"limit": "1-20 (default 10)"}},
    {"name": "list_actions_catalog", "description": "Every mutating action the AI can propose, with risk levels.", "args": {}},
]

# mutating tool surface exposed to the model (proposals only — never executed inline)
ACTION_TOOLS = [
    {"name": "set_org_plan", "risk": 2, "args": {"org_id": "org UUID", "plan": "legacy identifier"}, "desc": "Compatibility action; does not modify commercial terms or access entitlements."},
    {"name": "suspend_org", "risk": 3, "args": {"org_id": "org UUID", "reason": "why"}, "desc": "Suspend an organization and revoke all member sessions."},
    {"name": "activate_org", "risk": 3, "args": {"org_id": "org UUID"}, "desc": "Reactivate a suspended organization."},
    {"name": "disable_user", "risk": 2, "args": {"user_id": "user UUID", "reason": "why"}, "desc": "Suspend a user account and revoke sessions. Never allowed on operators."},
    {"name": "enable_user", "risk": 1, "args": {"user_id": "user UUID"}, "desc": "Reinstate a suspended user."},
    {"name": "force_logout_user", "risk": 2, "args": {"user_id": "user UUID"}, "desc": "Revoke all live sessions of a user."},
    {"name": "cancel_booking", "risk": 1, "args": {"booking_id": "booking UUID", "reason": "why"}, "desc": "Cancel one booking."},
    {"name": "set_feature_flag", "risk": 1, "args": {"key": "flag key", "is_enabled_globally": "true|false"}, "desc": "Toggle a global feature flag."},
    {"name": "update_system_setting", "risk": 2, "args": {"key": "setting key", "value": "new JSON value"}, "desc": "Change a platform setting (e.g. site_name, default_locale)."},
    {"name": "mark_payment_paid", "risk": 1, "args": {"payment_id": "payment UUID"}, "desc": "Mark a pending payment record as paid."},
]

# --------------------------------------------------------------------------------------
# read-tool execution (safe, inline)
# --------------------------------------------------------------------------------------

def _trim(value, cap=MAX_TOOL_RESULT_CHARS):
    out = json.dumps(value, default=str)
    return value if len(out) <= cap else json.loads(out[:cap] and json.dumps(value, default=str)[:cap] or "{}")


def execute_read_tool(name: str, args: dict) -> dict:
    from apps.control import services as ctl

    args = args or {}
    if name == "platform_overview":
        return ctl.platform_overview()
    if name == "query_users":
        from apps.accounts.models import User

        qs = User.objects.all().order_by("-created_at")
        if q := args.get("q"):
            from django.db.models import Q

            qs = qs.filter(Q(email__icontains=q) | Q(full_name__icontains=q))
        if args.get("status") == "suspended":
            qs = qs.filter(is_suspended=True)
        elif args.get("status") == "active":
            qs = qs.filter(is_active=True, is_suspended=False)
        return {"items": [
            {"id": str(u.id), "email": u.email, "full_name": u.full_name or "",
             "is_active": u.is_active, "is_suspended": u.is_suspended,
             "is_platform_admin": u.is_platform_admin,
             "two_fa": bool(u.is_2fa_enabled and u.twofa_confirmed_at)}
            for u in qs[: min(20, max(1, int(args.get("limit", 10))))]
        ]}
    if name == "query_orgs":
        from apps.orgs.models import Organization

        qs = Organization.objects.all().order_by("-created_at")
        if q := args.get("q"):
            from django.db.models import Q

            qs = qs.filter(Q(name__icontains=q) | Q(slug__icontains=q))
        if args.get("status"):
            qs = qs.filter(status=args["status"])
        if args.get("plan"):
            qs = qs.filter(plan=args["plan"])
        return {"items": [
            {"id": str(o.id), "name": o.name, "slug": o.slug, "plan": "standard",
             "status": o.status, "created_at": o.created_at.isoformat()}
            for o in qs[: min(20, max(1, int(args.get("limit", 10))))]
        ]}
    if name == "query_bookings":
        from apps.scheduling.models import Booking

        qs = Booking.objects.select_related("org").order_by("-created_at")
        if args.get("org"):
            qs = qs.filter(org__slug=args["org"])
        if args.get("status"):
            qs = qs.filter(status=args["status"])
        return {"items": [
            {"id": str(b.id), "org": b.org.slug if b.org else None, "attendee": b.attendee_name,
             "starts_at": b.starts_at.isoformat(), "status": b.status}
            for b in qs[: min(20, max(1, int(args.get("limit", 10))))]
        ]}
    if name == "org_entitlements":
        from apps.orgs.models import Organization

        from core.entitlements import org_entitlements

        org = Organization.objects.filter(slug=args.get("org", "")).first()
        if not org:
            raise ApiError(404, "org_not_found", "Organization not found.")
        return org_entitlements(org)
    if name == "query_audit":
        from apps.platform.models import AuditLog

        qs = AuditLog.objects.select_related("actor_user").order_by("-created_at")
        if args.get("action"):
            qs = qs.filter(action=args["action"])
        return {"items": [
            {"id": a.id, "action": a.action, "actor": a.actor_user.email if a.actor_user else "",
             "target_type": a.target_type, "target_id": a.target_id,
             "created_at": a.created_at.isoformat()}
            for a in qs[: min(20, max(1, int(args.get("limit", 10))))]
        ]}
    if name == "query_security_events":
        from apps.platform.models import AuditLog

        qs = AuditLog.objects.filter(action="security.event").order_by("-created_at")
        return {"items": [
            {"id": a.id, "action": a.action, "metadata": a.metadata,
             "created_at": a.created_at.isoformat()}
            for a in qs[: min(20, max(1, int(args.get("limit", 10))))]
        ]}
    if name == "system_health":
        from core.health import full_health

        _, payload = full_health()
        from core.ratelimit import redis_client

        try:
            payload["celery_queue_depth"] = redis_client().llen("celery")
        except Exception:  # noqa: BLE001
            payload["celery_queue_depth"] = None
        return payload
    if name == "query_payments":
        from apps.platform.models import PaymentRecord

        qs = PaymentRecord.objects.select_related("org").order_by("-created_at")
        return {"items": [
            {"id": str(p.id), "org": p.org.slug, "amount_cents": p.amount_cents,
             "currency": p.currency, "status": p.status, "created_at": p.created_at.isoformat()}
            for p in qs[: min(20, max(1, int(args.get("limit", 10))))]
        ]}
    if name == "list_actions_catalog":
        return {
            "actions": [
                {"name": n, "risk": spec["risk"], "label": spec["label"], "args": spec["args"]}
                for n, spec in ctl.ACTION_CATALOG.items()
            ],
            "mode": ai_mode(),
        }
    raise ApiError(400, "unknown_tool", f"Unknown read tool: {name}")


def propose_action(name: str, args: dict, rationale: str, thread, operator) -> dict:
    """Create a proposed ControlAiAction (or execute immediately in autonomous
    mode when risk allows). Returns the action dict."""
    from apps.control.models import ControlAiAction
    from apps.control import services as ctl

    spec = next((t for t in ACTION_TOOLS if t["name"] == name), None)
    if spec is None:
        raise ApiError(400, "unknown_action", f"Unknown action tool: {name}")
    missing = [k for k in spec["args"] if args.get(k) in (None, "")]
    if missing:
        raise ApiError(400, "missing_action_args", f"Missing arguments for {name}: {', '.join(missing)}")

    mode = ai_mode()
    action = ControlAiAction.objects.create(
        kind=name, risk=spec["risk"], arguments=args,
        rationale=rationale or "", thread=thread, proposed_by="ai", status="proposed",
    )
    if mode["mode"] == "autonomous" and spec["risk"] <= int(mode["auto_approve_max_risk"]):
        return _execute_ai_action(action, operator=None)
    return _action_dict(action)


def _action_dict(a) -> dict:
    return {
        "id": str(a.id), "kind": a.kind, "risk": a.risk, "status": a.status,
        "arguments": a.arguments, "rationale": a.rationale,
        "result": a.result, "error": a.error,
        "proposed_by": a.proposed_by,
        "created_at": a.created_at.isoformat(),
        "decided_at": a.decided_at.isoformat() if a.decided_at else None,
        "executed_at": a.executed_at.isoformat() if a.executed_at else None,
    }


def _execute_ai_action(action, *, operator) -> dict:
    from apps.control.models import ControlAiAction
    from apps.control import services as ctl
    from core.audit import audit

    try:
        result = ctl.execute_action(
            action.kind, action.arguments,
            actor_user=operator, via="ai",
        )
        action.status = "executed"
        action.result = result
        action.executed_at = utcnow()
        action.decided_at = utcnow()
        if operator is None:
            action.rationale = (action.rationale + " [auto-approved]").strip()
        else:
            action.decided_by = operator
        action.save()
        audit("ai.action_executed", actor_id=str(operator.id) if operator else None,
              target_type="ai_action", target_id=str(action.id),
              metadata={"kind": action.kind, "arguments": action.arguments, "result": result,
                        "auto": operator is None}, request=None)
        out = _action_dict(action)
        out["executed"] = True
        return out
    except Exception as exc:  # noqa: BLE001
        action.status = "failed"
        action.error = str(exc)[:2000]
        action.save()
        audit("ai.action_failed", target_type="ai_action", target_id=str(action.id),
              metadata={"kind": action.kind, "error": action.error}, request=None)
        out = _action_dict(action)
        out["executed"] = False
        return out


# --------------------------------------------------------------------------------------
# mode (chat vs autonomous) — stored in SystemSetting
# --------------------------------------------------------------------------------------

def ai_mode() -> dict:
    from apps.platform.services.settings_service import get_setting

    raw = get_setting("ai_control_mode") or {}
    mode = raw.get("mode", "chat") if isinstance(raw, dict) else "chat"
    max_risk = raw.get("auto_approve_max_risk", 1) if isinstance(raw, dict) else 1
    return {
        "mode": "autonomous" if mode == "autonomous" else "chat",
        "auto_approve_max_risk": max(0, min(3, int(max_risk))),
    }


def set_ai_mode(mode: str, auto_approve_max_risk: int, operator) -> dict:
    from apps.platform.services.settings_service import set_setting
    from core.audit import audit

    if mode not in ("chat", "autonomous"):
        raise ApiError(400, "invalid_mode", "mode must be 'chat' or 'autonomous'.")
    payload = {"mode": mode, "auto_approve_max_risk": max(0, min(3, int(auto_approve_max_risk)))}
    set_setting("ai_control_mode", payload)
    audit("ctl.ai_mode_changed", actor_id=str(operator.id) if operator else None,
          target_type="system_setting", target_id="ai_control_mode", metadata=payload)
    return payload


def ai_status() -> dict:
    from core.local_ai import ai_health

    health = ai_health()
    return {
        "configured": health["online"],
        "provider": health["provider"],
        "model": health["model"] or health["configured_model"],
        "external_api_key": False,
        **ai_mode(),
    }


# --------------------------------------------------------------------------------------
# providers
# --------------------------------------------------------------------------------------

SYSTEM_PROMPT = """You are the AetherSchedule Operator Assistant — an AI copilot embedded in the private platform control console (admin.aetherschedule.com). You help operators run the scheduling platform.

Rules:
1. You can inspect the platform freely with the read tools. Use them before answering data questions; never invent numbers.
2. To change anything, you must propose an action with propose_action. In chat mode every action waits for operator approval. In autonomous mode low-risk actions (within the configured threshold) execute immediately — say so plainly in your answer.
3. Never reveal secrets, tokens, API keys or password hashes — the tools cannot return them, and you must not guess them.
4. Be concise, factual and operator-grade. Prefer tables for lists. Always mention the risk level when you propose an action.
5. If a read tool errors or returns nothing, say so instead of guessing.
"""


def _tool_def_specs() -> list[dict]:
    props = {}
    required = []
    defs = []
    for t in READ_TOOLS:
        props = {k: {"type": "string", "description": v} for k, v in t["args"].items()}
        defs.append({
            "type": "function",
            "function": {
                "name": t["name"], "description": t["description"],
                "parameters": {"type": "object", "properties": props, "required": list(t["args"].keys()) if all(v for v in t["args"].values()) else []},
            },
        })
    for t in ACTION_TOOLS:
        props = {k: {"type": "string", "description": v} for k, v in t["args"].items()}
        defs.append({
            "type": "function",
            "function": {
                "name": t["name"],
                "description": f"[ACTION risk={t['risk']}] {t['desc']}",
                "parameters": {"type": "object", "properties": props, "required": list(t["args"].keys())},
            },
        })
    return defs


def _chat_model(messages: list[dict]) -> dict:
    """Chat completion against the platform's own LOCAL open-weight model
    (core.local_ai)."""
    from core.local_ai import chat_completion

    return chat_completion(messages, tools=_tool_def_specs(), temperature=0.2)


class MockProvider:
    """Deterministic offline provider — used when AETHER_AI_MODE == "mock".

    Scripted flow so tests and demos exercise the full read → propose →
    approve pipeline without any network access:
      * "<verb> org <slug>" (suspend/activate/disable ...) → resolve the org
        with query_orgs, then propose the matching action
      * data questions → platform_overview read tool, then summarise
    """

    def __init__(self):
        self.pending_tool = None   # (name, args) queued for this round

    def chat(self, messages: list[dict]) -> dict:
        last_user = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
        low = last_user.lower()
        # find the latest tool result (if any)
        tool_msgs = [m for m in messages if m.get("role") == "tool"]

        if tool_msgs:
            last_tool = tool_msgs[-1]
            content = last_tool.get("content") or "{}"
            if last_tool.get("tool_call_id", "").startswith("call-read-orgs"):
                try:
                    items = json.loads(content).get("items", [])
                except json.JSONDecodeError:
                    items = []
                if not items:
                    return {"choices": [{"message": {"role": "assistant", "content": (
                        "I could not find that organization via query_orgs. No action proposed."
                    )}}]}
                org = items[0]
                kind = self.pending_tool or "suspend_org"
                self.pending_tool = None
                args = {"org_id": org["id"], "reason": "AI demo proposal"}
                if kind == "set_org_plan":
                    args["plan"] = "business"
                return {"choices": [{"message": {
                    "role": "assistant", "content": "",
                    "tool_calls": [{
                        "id": "call-propose-1", "type": "function",
                        "function": {"name": f"propose_{kind}", "arguments": json.dumps(args)},
                    }],
                }}]}
            if last_tool.get("tool_call_id", "").startswith("call-propose"):
                return {"choices": [{"message": {"role": "assistant", "content": (
                    "Proposal recorded. Open the Approvals queue to review it — the risk level is shown per action. "
                    "In autonomous mode, actions within the auto-approve threshold execute immediately."
                )}}]}
            # generic read-tool result → summarise verbatim (bounded)
            return {"choices": [{"message": {"role": "assistant", "content": (
                "Live platform data (queried via tools):\n\n" + content[:1200]
            )}}]}

        # no tool result yet → decide what to do from the user text
        words = low.split()
        verbs = {"suspend": "suspend_org", "activate": "activate_org",
                 "disable": "disable_user", "reinstate": "enable_user"}
        if "org" in words and any(v in low for v in verbs):
            # take the token right after "org" when present ("suspend org demo-org")
            idx = words.index("org")
            slug = words[idx + 1] if idx + 1 < len(words) and words[idx + 1] not in ("because", "for") else (words[-1] if words else "unknown")
            kind = next((verbs[v] for v in verbs if v in low), "suspend_org")
            self.pending_tool = kind
            return {"choices": [{"message": {
                "role": "assistant", "content": "",
                "tool_calls": [{
                    "id": "call-read-orgs-1", "type": "function",
                    "function": {"name": "query_orgs", "arguments": json.dumps({"q": slug})},
                }],
            }}]}
        return {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{
                "id": "call-read-overview-1", "type": "function",
                "function": {"name": "platform_overview", "arguments": "{}"},
            }],
        }}]}


def run_turn(thread, operator, user_content: str) -> dict:
    """One user turn → tool loop → assistant reply.

    Persists messages; executes read tools inline; persists action proposals.
    Returns {"reply": str, "actions": [action_dict...]}.

    Runs on the platform's own LOCAL open-weight model (core.local_ai).
    Setting AETHER_AI_MODE="mock" forces the deterministic offline provider
    (used by the test-suite and offline demos).
    """
    from apps.control.models import ControlAiMessage

    use_mock = (getattr(settings, "AETHER_AI_MODE", "") or "") == "mock"
    if not use_mock:
        from core.local_ai import server_models

        if not server_models():
            raise ApiError(503, "ai_not_configured",
                           "The local Aether AI model is not reachable. Start Ollama and pull the "
                           "configured model (AETHER_AI_MODEL) to enable the operator copilot.")

    ControlAiMessage.objects.create(thread=thread, role="user", content=user_content[:8000])
    history = [
        {"role": "system", "content": SYSTEM_PROMPT},
        # replay only narrative turns — tool rows belong to their own turn's
        # transcript and cannot be stitched into a fresh OpenAI conversation
        *[{"role": m.role, "content": m.content}
          for m in thread.messages.all()
          if m.role in ("user", "assistant") and m.content and not m.tool_name],
    ]

    actions: list[dict] = []
    reply = ""
    mock = MockProvider() if use_mock else None
    for _ in range(MAX_TOOL_ROUNDS):
        if mock:
            data = mock.chat(history)
        else:
            data = _chat_model(history)
        msg = data["choices"][0]["message"]
        tool_calls = msg.get("tool_calls") or []

        if not tool_calls:
            reply = msg.get("content") or ""
            ControlAiMessage.objects.create(thread=thread, role="assistant", content=reply)
            break

        history.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": tool_calls})
        for call in tool_calls:
            fname = call["function"]["name"]
            try:
                fargs = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                fargs = {}
            if fname == "propose_platform_overview":
                fname, fargs = "platform_overview", {}
            if fname.startswith("propose_"):
                real = fname[len("propose_"):]
                rationale = fargs.pop("rationale", "")
                ControlAiMessage.objects.create(
                    thread=thread, role="tool", tool_name=real,
                    content=json.dumps({"proposed": True}),
                    tool_payload={"arguments": fargs, "rationale": rationale},
                )
                try:
                    outcome = propose_action(real, fargs, rationale, thread, operator)
                    actions.append(outcome)
                    tool_content = json.dumps({"proposal": outcome}, default=str)
                except ApiError as exc:
                    tool_content = json.dumps({"error": exc.message})
                history.append({"role": "tool", "tool_call_id": call["id"], "content": tool_content})
                continue
            # read tool — execute inline
            try:
                result = execute_read_tool(fname, fargs)
                tool_content = json.dumps(result, default=str)[:MAX_TOOL_RESULT_CHARS]
                ok = True
            except ApiError as exc:
                tool_content = json.dumps({"error": exc.message})
                ok = False
            except Exception as exc:  # noqa: BLE001
                tool_content = json.dumps({"error": str(exc)})
                ok = False
            ControlAiMessage.objects.create(
                thread=thread, role="tool", tool_name=fname,
                content=tool_content, tool_payload={"ok": ok},
            )
            history.append({"role": "tool", "tool_call_id": call["id"], "content": tool_content})
    else:
        reply = "I stopped after too many tool rounds to stay safe."
        ControlAiMessage.objects.create(thread=thread, role="assistant", content=reply)

    thread.save()  # bump updated_at
    return {"reply": reply or "(no reply)", "actions": actions}
