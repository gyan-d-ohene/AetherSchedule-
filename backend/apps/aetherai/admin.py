"""Admin registration for Aether AI — full control inside the Django
administrator panel: conversations, messages, memories, knowledge index and
the AI action audit trail."""
from __future__ import annotations

from django.contrib import admin

from apps.aetherai.models import AiActionLog, AiConversation, AiKnowledge, AiMemory, AiMessage


@admin.register(AiConversation)
class AiConversationAdmin(admin.ModelAdmin):
    list_display = ("title", "user", "surface", "message_count", "last_message_at", "created_at")
    search_fields = ("title", "user__email", "summary")
    list_filter = ("surface", "is_archived")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("user",)


@admin.register(AiMessage)
class AiMessageAdmin(admin.ModelAdmin):
    list_display = ("role", "conversation", "tool_name", "latency_ms", "model", "created_at")
    list_filter = ("role", "model")
    search_fields = ("content", "conversation__title")
    readonly_fields = ("created_at", "updated_at")
    raw_id_fields = ("conversation",)


@admin.register(AiMemory)
class AiMemoryAdmin(admin.ModelAdmin):
    list_display = ("kind", "user", "content", "importance", "use_count", "last_recalled_at")
    list_filter = ("kind", "importance")
    search_fields = ("content", "user__email", "key")
    readonly_fields = ("created_at", "updated_at", "embedding")
    raw_id_fields = ("user", "conversation")


@admin.register(AiKnowledge)
class AiKnowledgeAdmin(admin.ModelAdmin):
    list_display = ("title", "scope", "ref_slug", "version", "source", "updated_at")
    list_filter = ("scope",)
    search_fields = ("title", "content", "keywords", "ref_slug")
    readonly_fields = ("created_at", "updated_at", "embedding")
    actions = ("action_reindex",)

    @admin.action(description="Re-embed selected knowledge rows with the local model")
    def action_reindex(self, request, queryset):
        from core.deepseek_client import embed, hash_fallback_vector

        try:
            vecs = embed([f"{k.title}. {k.content}"[:900] for k in queryset])
            for k, vec in zip(queryset, vecs):
                k.embedding = vec
                k.version += 1
                k.save(update_fields=["embedding", "version", "updated_at"])
            self.message_user(request, f"Re-embedded {len(vecs)} rows.")
        except Exception as exc:  # noqa: BLE001
            self.message_user(request, f"Embedding failed ({exc}); used hash fallback.",
                              level="WARNING")
            for k in queryset:
                k.embedding = hash_fallback_vector(f"{k.title} {k.content}"[:900])
                k.save(update_fields=["embedding", "updated_at"])


@admin.register(AiActionLog)
class AiActionLogAdmin(admin.ModelAdmin):
    list_display = ("tool", "user", "status", "created_at")
    list_filter = ("tool", "status")
    search_fields = ("tool", "user__email", "error")
    readonly_fields = ("created_at", "updated_at", "arguments", "result", "error")
    raw_id_fields = ("user", "conversation")
