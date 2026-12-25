"""Aether AI REST surface (/api/v1/ai/*, also mounted at /api/v1/mobile/ai/*).

Auth: platform JWT (same session family as web + mobile app). AI surfaces are
subscription-gated by apps.billing.middleware (402 + upgrade path).

  GET  /api/v1/ai/status                    — model, provider (always local), capabilities
  POST /api/v1/ai/chat                     — one chat turn {message, conversation_id?}
  GET  /api/v1/ai/conversations            — chat history list
  GET  /api/v1/ai/conversations/<id>       — full thread
  PATCH/DELETE /api/v1/ai/conversations/<id>  — rename / delete one thread
  DELETE /api/v1/ai/history                — delete ALL chat history for the caller
  GET  /api/v1/ai/memories                 — everything the AI remembers about you
  DELETE /api/v1/ai/memories/<id>          — forget one memory
  POST /api/v1/ai/memories/forget-all      — forget everything (chat summaries included)
  POST /api/v1/ai/knowledge/sync           — re-index the DB into AI knowledge
"""
from __future__ import annotations

from django.http import JsonResponse

from core.api import ApiError, api_route

from apps.aetherai import knowledge, memory
from apps.aetherai.models import AiConversation, AiMessage
from apps.aetherai.service import get_or_create_conversation, run_user_turn


def _user(request):
    from apps.accounts.models import User

    u = User.objects.filter(id=request.auth.user_id, is_active=True).first()
    if not u:
        raise ApiError(401, "account_unavailable", "Account is unavailable.")
    return u


# --------------------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def ai_status(request):
    from core.deepseek_client import ai_health

    health = ai_health()
    from apps.billing.usage import check_ai_access

    user = _user(request)
    gate = check_ai_access(user)
    return JsonResponse({
        "provider": "deepseek",
        "external_api_key": health["external_api_key"],
        "api_key_configured": health["api_key_configured"],
        "online": health["online"],
        "model": health["model"],
        "configured_model": health["configured_model"],
        "reasoner_model": health["reasoner_model"],
        "embed_provider": health["embed_provider"],
        "models_installed": health["models_installed"],
        "ai_enabled": gate["allowed"],
        "gate_code": gate["code"],
        "usage": gate["usage"],
        "capabilities": ["chat", "deep_memory", "platform_knowledge", "booking_tools",
                         "search", "history", "memory_management"],
        "knowledge_chunks": knowledge_rows(),
        "memory_rows": memory.AiMemory.objects.filter(user=_user(request)).exclude(kind="summary").count(),
    })


def knowledge_rows() -> int:
    from apps.aetherai.models import AiKnowledge

    return AiKnowledge.objects.count()


# --------------------------------------------------------------------------------------
# chat
# --------------------------------------------------------------------------------------

@api_route(methods=("POST",), auth="user", rate="30/300")
def ai_chat(request):
    """One assistant turn. Body: {"message": str, "conversation_id": uuid?}."""
    user = _user(request)
    body = request.json or {}
    message = (body.get("message") or "").strip()
    if not message:
        raise ApiError(400, "empty_message", "Field 'message' is required.")
    conversation = get_or_create_conversation(user, body.get("conversation_id"),
                                              surface=body.get("surface") or "app")
    outcome = run_user_turn(user, conversation, message, request=request)
    return JsonResponse(outcome)


# --------------------------------------------------------------------------------------
# conversations / history
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def conversations_list(request):
    user = _user(request)
    qs = AiConversation.objects.filter(user=user, is_archived=False)
    items = [{
        "id": str(c.id), "title": c.title, "message_count": c.message_count,
        "summary": (c.summary or "")[:200],
        "created_at": c.created_at.isoformat(),
        "last_message_at": c.last_message_at.isoformat() if c.last_message_at else None,
    } for c in qs[:100]]
    return JsonResponse({"items": items, "total": len(items)})


@api_route(methods=("GET",), auth="user", rate="120/60")
def conversation_detail(request, conversation_id):
    user = _user(request)
    conv = AiConversation.objects.filter(id=conversation_id, user=user).first()
    if not conv:
        raise ApiError(404, "conversation_not_found", "Conversation not found.")
    msgs = [{
        "id": str(m.id), "role": m.role, "content": m.content,
        "model": m.model, "latency_ms": m.latency_ms,
        "tools": (m.tool_payload or {}).get("tools", []),
        "created_at": m.created_at.isoformat(),
    } for m in conv.messages.all()[:500]]
    return JsonResponse({"id": str(conv.id), "title": conv.title, "summary": conv.summary,
                         "messages": msgs})


@api_route(methods=("PATCH", "DELETE"), auth="user", rate="60/60")
def conversation_update(request, conversation_id):
    user = _user(request)
    conv = AiConversation.objects.filter(id=conversation_id, user=user).first()
    if not conv:
        raise ApiError(404, "conversation_not_found", "Conversation not found.")
    if request.method == "DELETE":
        conv.delete()
        return JsonResponse({"deleted": True, "id": conversation_id})
    body = request.json or {}
    if "title" in body:
        conv.title = (body.get("title") or "New chat")[:120]
    if body.get("archive") is True:
        conv.is_archived = True
    conv.save()
    return JsonResponse({"id": str(conv.id), "title": conv.title})


@api_route(methods=("DELETE",), auth="user", rate="20/60")
def history_delete_all(request):
    """Delete the caller's ENTIRE chat history (conversations + messages +
    per-thread summaries). Long-term memories are managed separately."""
    user = _user(request)
    count, _ = AiConversation.objects.filter(user=user).delete()
    memory.forget_all(user, include_summaries=True)
    from core.audit import audit

    audit("ai.history_deleted", actor_id=str(user.id), target_type="ai_history",
          metadata={"conversations_removed": count}, request=None)
    return JsonResponse({"deleted": True, "conversations_removed": count})


# --------------------------------------------------------------------------------------
# memories (deep memory management)
# --------------------------------------------------------------------------------------

@api_route(methods=("GET",), auth="user", rate="120/60")
def memories_list(request):
    user = _user(request)
    rows = memory.AiMemory.objects.filter(user=user).exclude(kind="summary")[:200]
    return JsonResponse({"items": memory.serialize(list(rows)), "total": rows.count()})


@api_route(methods=("DELETE",), auth="user", rate="60/60")
def memory_delete(request, memory_id):
    user = _user(request)
    if not memory.forget(user, memory_id):
        raise ApiError(404, "not_found", "Memory not found.")
    return JsonResponse({"forgotten": True, "id": memory_id})


@api_route(methods=("POST",), auth="user", rate="20/60")
def memories_forget_all(request):
    user = _user(request)
    count = memory.forget_all(user, include_summaries=True)
    from core.audit import audit

    audit("ai.memory_forgotten", actor_id=str(user.id), target_type="ai_memory",
          metadata={"memories_removed": count}, request=None)
    return JsonResponse({"forgotten": True, "memories_removed": count})


# --------------------------------------------------------------------------------------
# knowledge
# --------------------------------------------------------------------------------------

@api_route(methods=("POST",), auth="user", rate="6/300")
def knowledge_sync(request):
    outcome = knowledge.sync_all()
    return JsonResponse({"synced": outcome})
