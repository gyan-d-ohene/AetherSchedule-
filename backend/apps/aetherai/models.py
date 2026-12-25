"""Aether AI models — conversations, chat history, deep persistent memory and
the whole-platform knowledge index.

Everything the AI knows lives in the platform's own database:

  * AiConversation / AiMessage — the user-facing chat (mobile app + web),
    full history, deletable per conversation and globally.
  * AiMemory — deep long-term memory, extracted by the local model from the
    user's conversations and persisted in the DB. It survives across
    conversations and sessions and is fully user-visible and user-erasable
    (per memory or "forget everything").
  * AiKnowledge — the AI's factual model of the product itself: platform
    capabilities, business profiles, event types, bookings surface, developer
    platform docs — re-indexed from the live DB so the assistant always knows
    "everything about the app, because it is part of the DB".

Embeddings (768-dim, L2-normalised, local nomic-embed-text) are stored as
JSONField vectors and compared with a dot-product cosine in Python after a
cheap keyword pre-filter — fast on SQLite and Postgres alike with no vector
extension requirement.
"""
from __future__ import annotations

import uuid

from django.db import models

from aether_shared.utils import utcnow

from core.deepseek_client import EMBED_DIM


def _default_vector() -> list[float]:
    return [0.0] * EMBED_DIM


class TimeStamps(models.Model):
    created_at = models.DateTimeField(default=utcnow, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class AiConversation(TimeStamps):
    """One chat thread between a user and Aether (the platform's own AI)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="ai_conversations")
    title = models.CharField(max_length=120, blank=True, default="New chat")
    surface = models.CharField(max_length=20, default="app")  # app | web | admin
    summary = models.TextField(blank=True, default="")  # rolling context summary
    is_archived = models.BooleanField(default=False)
    message_count = models.PositiveIntegerField(default=0)
    last_message_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-last_message_at", "-updated_at")
        indexes = [models.Index(fields=["user", "-updated_at"])]

    def __str__(self) -> str:
        return f"{self.title} ({self.user_id})"


class AiMessage(TimeStamps):
    """A single chat turn. role: user | assistant | system | tool."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    conversation = models.ForeignKey(AiConversation, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=12)
    content = models.TextField(blank=True, default="")
    model = models.CharField(max_length=80, blank=True, default="")  # local model used
    tool_name = models.CharField(max_length=64, blank=True, default="")
    tool_payload = models.JSONField(default=dict, blank=True)
    latency_ms = models.PositiveIntegerField(default=0)
    tokens = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("created_at",)
        indexes = [models.Index(fields=["conversation", "created_at"])]

    def __str__(self) -> str:
        return f"{self.role}: {self.content[:48]}"


class AiMemory(TimeStamps):
    """Deep persistent memory about a user, extracted and recalled by the AI.

    kind: fact | preference | goal | entity | correction | summary
    scope: user-level (cross-conversation) unless conversation FK is set, in
    which case it is a rolling summary scoped to one thread.
    """

    KINDS = (
        ("fact", "Fact"),
        ("preference", "Preference"),
        ("goal", "Goal"),
        ("entity", "Entity"),
        ("correction", "Correction"),
        ("summary", "Conversation summary"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="ai_memories")
    conversation = models.ForeignKey(AiConversation, null=True, blank=True, on_delete=models.CASCADE,
                                     related_name="memories")
    kind = models.CharField(max_length=16, choices=KINDS, default="fact")
    key = models.CharField(max_length=120, blank=True, default="")  # dedupe/lookup key
    content = models.TextField()
    embedding = models.JSONField(default=_default_vector)
    importance = models.PositiveSmallIntegerField(default=1)  # 0..3
    source_message = models.TextField(blank=True, default="")
    use_count = models.PositiveIntegerField(default=0)
    last_recalled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-importance", "-updated_at")
        indexes = [models.Index(fields=["user", "kind"])]
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="uniq_ai_memory_user_key",
                                               condition=~models.Q(key=""))]

    def __str__(self) -> str:
        return f"[{self.kind}] {self.content[:60]}"


class AiKnowledge(TimeStamps):
    """Indexed chunk of platform truth: what the AI knows about the product
    and its live data. scope: platform | org | event_type | booking_policy |
    developer | guide. Visible to the user assistant only when the viewer is
    allowed to see that scope (org rows require ownership/follow)."""

    SCOPES = (
        ("platform", "Platform"),
        ("org", "Business"),
        ("event_type", "Event type"),
        ("booking_policy", "Booking policy"),
        ("developer", "Developer platform"),
        ("guide", "Guide / how-to"),
    )
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope = models.CharField(max_length=20, choices=SCOPES, default="platform", db_index=True)
    ref_id = models.CharField(max_length=64, blank=True, default="")  # org id, event-type id…
    ref_slug = models.SlugField(max_length=140, blank=True, default="")
    title = models.CharField(max_length=200)
    content = models.TextField()
    keywords = models.CharField(max_length=400, blank=True, default="")
    embedding = models.JSONField(default=_default_vector)
    version = models.PositiveIntegerField(default=1)
    source = models.CharField(max_length=80, blank=True, default="")  # e.g. "db:orgs", "doc:security"
    is_public = models.BooleanField(default=True)

    class Meta:
        ordering = ("scope", "title")
        indexes = [models.Index(fields=["scope", "ref_id"])]
        constraints = [models.UniqueConstraint(fields=["scope", "ref_id", "title"],
                                               name="uniq_ai_knowledge_chunk")]

    def __str__(self) -> str:
        return f"{self.scope}: {self.title}"


class AiActionLog(TimeStamps):
    """Audit trail of tool-backed actions the AI took on behalf of a user
    (booking created/cancelled, business searched …). Never raw secrets."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey("accounts.User", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="ai_actions")
    conversation = models.ForeignKey(AiConversation, null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name="actions")
    tool = models.CharField(max_length=64)
    arguments = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=16, default="ok")  # ok | failed
    error = models.TextField(blank=True, default="")

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.tool} ({self.status})"
