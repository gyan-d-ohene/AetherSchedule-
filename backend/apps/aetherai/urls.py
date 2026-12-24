"""Aether AI URL wiring — mounted at /api/v1/ai/ (config.urls)."""
from __future__ import annotations

from django.urls import path

from apps.aetherai import api

urlpatterns = [
    path("status", api.ai_status),
    path("chat", api.ai_chat),
    path("conversations", api.conversations_list),
    path("conversations/<uuid:conversation_id>", api.conversation_update),
    path("conversations/<uuid:conversation_id>/messages", api.conversation_detail),
    path("history", api.history_delete_all),
    path("memories", api.memories_list),
    path("memories/forget-all", api.memories_forget_all),
    path("memories/<uuid:memory_id>", api.memory_delete),
    path("knowledge/sync", api.knowledge_sync),
]
