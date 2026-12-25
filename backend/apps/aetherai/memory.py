"""Deep memory — what makes Aether remember.

The local model reads every user turn and distills durable facts about the
person ("prefers mornings", "manager at Glow Studio", "always books 30-min
demos"). Memory rows live in the platform DB, are embedded for semantic
recall, survive across conversations, and are fully user-controllable:

  * recall()       — top-k semantic + importance-ranked memories for a turn
  * extract()      — persist candidate memories distilled from a user message
  * summarize()    — rolling per-conversation summary (compact long threads)
  * forget() / forget_all() — user-facing erasure

Extraction runs on the SAME local open-weight model as chat — no external
API — and is best-effort: any parse failure simply means "nothing new to
remember" and never breaks a chat turn.
"""
from __future__ import annotations

import logging
import re

from django.conf import settings
from django.db.models import F

from core.deepseek_client import cosine, embed, extract_json, hash_fallback_vector


def _log_internal_usage(data: dict, *, surface: str, conversation=None) -> None:
    """Ledger internal model calls (memory extraction, summaries) — Directive 6."""
    try:
        usage = (data or {}).get("usage") or {}
        if not usage:
            return
        from apps.billing.usage import record_usage, resolve_business_org

        user = getattr(conversation, "user", None)
        record_usage(org=resolve_business_org(user), user=user, surface=surface,
                     model=str((data or {}).get("model") or ""),
                     prompt_tokens=int(usage.get("prompt_tokens") or 0),
                     completion_tokens=int(usage.get("completion_tokens") or 0),
                     conversation_id=str(getattr(conversation, "id", "") or ""))
    except Exception:  # noqa: BLE001
        pass

from apps.aetherai.models import AiMemory

log = logging.getLogger("aether.ai.memory")

EXTRACT_PROMPT = """You maintain long-term memory for Aether, a booking platform assistant.
Extract durable facts about the user from the USER MESSAGE.

Return ONLY a JSON array — no prose, no schema text. Example for "Hi I'm Kofi, I prefer morning
appointments":
[{"kind": "entity", "key": "name_kofi", "content": "The user's name is Kofi.", "importance": 2},
 {"kind": "preference", "key": "prefers_morning", "content": "The user prefers morning appointments.", "importance": 2}]

Rules: memory-worthy durable facts only (name, preferences, goals, recurring organizations/people);
never store secrets, passwords, payment details, addresses or phone numbers; ignore chit-chat,
questions and one-off bookings; return [] when nothing qualifies. Max 3 items.
USER MESSAGE:
"""

SUMMARY_PROMPT = """Summarize the following conversation between a user and Aether (a booking
assistant) into at most 120 words. Keep names, dates, preferences and any decisions made.
Return only the summary text.
CONVERSATION:
"""


def _keyword_key(content: str) -> str:
    import re

    words = re.findall(r"[a-z0-9]{3,}", content.lower())[:4]
    return "_".join(words) or ""


def recall(user, query: str, *, limit: int | None = None,
           conversation=None) -> list[AiMemory]:
    """Semantic + importance-ranked memories for the current turn, plus the
    conversation's rolling summary when one exists. Marks recalled rows."""
    max_rows = limit or int(getattr(settings, "AETHER_AI_MAX_MEMORIES", 8))
    qs = AiMemory.objects.filter(user=user)
    summaries = []
    if conversation is not None:
        summaries = list(qs.filter(kind="summary", conversation=conversation)[:1])
    rows = list(qs.exclude(kind="summary").only("id", "kind", "key", "content", "embedding",
                                                "importance", "use_count")[:600])
    try:
        qvec = embed([query])[0]
    except Exception:  # noqa: BLE001 — embed model down: degrade, never fail chat
        qvec = hash_fallback_vector(query)

    def _score(m: AiMemory) -> float:
        base = cosine(qvec, m.embedding or [])
        keyword = 0.12 if _keyword_key(query) and _keyword_key(query) in (m.key or "") else 0.0
        return base + keyword + 0.05 * (m.importance or 0) + 0.01 * (m.use_count or 0)

    ranked = sorted(rows, key=_score, reverse=True)
    picked = [m for m in ranked if _score(m) > 0.18][: max_rows - len(summaries)]
    if picked:
        now_ids = [m.id for m in picked]
        AiMemory.objects.filter(id__in=now_ids).update(
            use_count=F("use_count") + 1, last_recalled_at=_now())
    return summaries + picked


def _now():
    from aether_shared.utils import utcnow

    return utcnow()


def extract(user, conversation, user_message: str, assistant_reply: str = "") -> list[AiMemory]:
    """Distill + persist new long-term memories from a finished turn.

    Two-stage, so memory NEVER silently fails on small models:
      1. the local model distills rich facts (JSON, best-effort parse);
      2. a deterministic regex pass adds anything obvious the model missed
         (name, preferences, goals, recurring businesses).
    """
    items: list[dict] = []
    prompt = EXTRACT_PROMPT + user_message[:1500]
    try:
        from core.deepseek_client import chat_completion as _cc

        data = _cc([{"role": "user", "content": prompt}], temperature=0.0, max_tokens=220)
        raw = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        _log_internal_usage(data, surface="memory", conversation=conversation)
        parsed = extract_json(raw)
        if isinstance(parsed, dict):
            parsed = [parsed]
        if isinstance(parsed, list):
            items = [i for i in parsed if isinstance(i, dict)]
    except Exception:  # noqa: BLE001 — model offline: regex fallback still runs
        pass
    items.extend(_regex_candidates(user_message))

    saved: list[AiMemory] = []
    seen_keys: set[str] = set()
    for item in items[:4]:
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or "").strip()[:400]
        if not content or len(content) < 6:
            continue
        low = content.lower()
        if any(tok in low for tok in ("password", "secret", "token ", "credit card", "ssn", "cvv")):
            continue  # hard privacy guard
        kind = str(item.get("kind") or "fact").lower()
        if kind not in {"fact", "preference", "goal", "entity", "correction"}:
            kind = "fact"
        try:
            importance = max(0, min(3, int(item.get("importance", 1))))
        except (TypeError, ValueError):
            importance = 1
        key = (str(item.get("key") or "").strip() or _keyword_key(content))[:120]
        if key in seen_keys:
            continue
        seen_keys.add(key)
        try:
            vec = embed([content])[0]
        except Exception:  # noqa: BLE001
            vec = hash_fallback_vector(content)
        # content-level dedupe: same fact phrased differently must not stack
        existing = None
        for cand in AiMemory.objects.filter(user=user).exclude(kind="summary")[:200]:
            if cand.content.strip().lower() == content.strip().lower() \
                    or cosine(vec, cand.embedding or []) > 0.92:
                existing = cand
                break
        if existing is not None:
            existing.content = content
            existing.embedding = vec
            existing.importance = max(existing.importance, importance)
            existing.source_message = user_message[:800]
            existing.save(update_fields=["content", "embedding", "importance",
                                         "source_message", "updated_at"])
            saved.append(existing)
            continue
        obj, _created = AiMemory.objects.update_or_create(
            user=user, key=key,
            defaults=dict(
                kind=kind, content=content, embedding=vec, importance=importance,
                conversation=None, source_message=user_message[:800],
                last_recalled_at=None,
            ),
        )
        saved.append(obj)
    if saved:
        log.info("aether_ai memory: +%d for user %s", len(saved), user.id)
    return saved


_NAME_RE = re.compile(r"\b(?:i am|i'm|im|my name is|call me|this is)\s+([A-Z][\w'-]{1,24})\b", re.I)
_PREFER_RE = re.compile(r"\b(?:i (?:prefer|like|love|usually want|always want)|usually|always)\s+"
                        r"([\w\s,]{4,60}?)(?:\.|!|$|\n)", re.I)
_GOAL_RE = re.compile(r"\b(?:i (?:want|need|plan) to|help me|looking to)\s+([\w\s,]{4,70}?)(?:\.|!|$|\n)", re.I)


def _regex_candidates(message: str) -> list[dict]:
    """Deterministic memory candidates — guarantees persistence even when the
    local model returns unparseable output."""
    out: list[dict] = []
    if m := _NAME_RE.search(message or ""):
        name = m.group(1).strip().title()
        if name.lower() not in ("here", "trying", "going", "new"):
            out.append({"kind": "entity", "key": f"name_{name.lower()}",
                        "content": f"The user's name is {name}.", "importance": 2})
    if m := _PREFER_RE.search(message or ""):
        out.append({"kind": "preference", "key": _keyword_key(m.group(1)) or "preference",
                    "content": f"The user prefers {m.group(1).strip().rstrip(', ')}.", "importance": 2})
    if m := _GOAL_RE.search(message or ""):
        out.append({"kind": "goal", "key": _keyword_key(m.group(1)) or "goal",
                    "content": f"The user wants to {m.group(1).strip().rstrip(', ')}.", "importance": 1})
    return out


def summarize(conversation) -> str | None:
    """Rolling summary of a long thread, persisted as a conversation-scoped
    memory so context survives while the prompt stays small and fast."""
    from apps.aetherai.models import AiMessage

    msgs = list(conversation.messages.filter(role__in=("user", "assistant"))
                .order_by("created_at"))
    if len(msgs) < 10:
        return None
    old = msgs[:-6]
    transcript = "\n".join(f"{m.role}: {m.content[:400]}" for m in old[-14:])
    from core.deepseek_client import chat_completion as _cc

    data = _cc([{"role": "user", "content": SUMMARY_PROMPT + transcript[:6000]}],
               temperature=0.1, max_tokens=200)
    _log_internal_usage(data, surface="summary", conversation=conversation)
    text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    text = (text or "").strip()[:1200]
    if not text:
        return None
    try:
        vec = embed([text])[0]
    except Exception:  # noqa: BLE001
        vec = hash_fallback_vector(text)
    row, _ = AiMemory.objects.update_or_create(
        user=conversation.user, conversation=conversation, kind="summary",
        key=f"summary_{conversation.id}",
        defaults=dict(content=text, embedding=vec, importance=2),
    )
    conversation.summary = text
    conversation.save(update_fields=["summary", "updated_at"])
    return text


def forget(user, memory_id: str) -> bool:
    deleted, _ = AiMemory.objects.filter(user=user, id=memory_id).delete()
    return bool(deleted)


def forget_all(user, *, include_summaries: bool = True) -> int:
    qs = AiMemory.objects.filter(user=user)
    if not include_summaries:
        qs = qs.exclude(kind="summary")
    count, _ = qs.delete()
    return count


def as_prompt(memories: list[AiMemory]) -> str:
    if not memories:
        return ""
    lines = []
    for m in memories:
        prefix = "Conversation so far" if m.kind == "summary" else {
            "fact": "Known fact", "preference": "Preference", "goal": "Goal",
            "entity": "Known entity", "correction": "Correction"}.get(m.kind, "Memory")
        lines.append(f"- {prefix}: {m.content}")
    return "\n".join(lines)


def serialize(memories: list[AiMemory]) -> list[dict]:
    return [{
        "id": str(m.id), "kind": m.kind, "content": m.content,
        "importance": m.importance, "use_count": m.use_count,
        "conversation_id": str(m.conversation_id) if m.conversation_id else None,
        "created_at": m.created_at.isoformat(),
    } for m in memories]
