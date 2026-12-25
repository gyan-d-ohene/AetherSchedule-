"""Aether AI — DeepSeek API client. The ONLY AI provider in the platform.

Every AI surface in the product (platform assistant, Aether X, operator
copilot, concierge, Customer Close agent, support bots, security scanning)
speaks through this module. Local inference (Ollama / open-weight weights)
has been fully retired in favour of the DeepSeek API:

    deepseek-chat       fast inference variant — ALL user-facing surfaces
                        (mobile assistant, web, Aether X, support bots)
    deepseek-reasoner   deep reasoning variant — STRICTLY internal tasks
                        (Customer Close agent, security scan review)

Design rules:
  * The API key NEVER comes from a .env file. It is loaded from the
    Bootstrap Store / Admin Dashboard (encrypted RuntimeConfig row) via
    ``aether_shared.runtime_config.get_secret`` — operators manage it from
    the administrator panel (Configuration → AI), not from the filesystem.
  * Flash-model priority: default model is always the fastest chat variant;
    ``reasoner_completion`` is the ONLY entry point to the reasoner and is
    reserved for internal agents.
  * RAG continuity: callers pass grounded context retrieved from the
    PostgreSQL AiKnowledge / CcVault tables into ``build_grounded_messages``;
    ``prune_context`` hard-caps that context before anything is sent.
  * Embeddings stay LOCAL and deterministic (hashed bag-of-words vectors,
    768-dim, L2-normalised) — DeepSeek offers no embeddings endpoint and the
    platform's external-API budget allows exactly four providers. Retrieval
    remains a two-stage pipeline: SQL keyword pre-filter → vector refinement
    on the subset → pruning to the token cap.
  * Missing/invalid configuration raises ApiError(503) with an operator-
    actionable message — the AI degrades gracefully, it never silently fails.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re

from django.conf import settings

from core.api import ApiError

log = logging.getLogger("aether.ai")

EMBED_DIM = 768  # local hashed embedding dimensionality (unchanged from V6)

CHAT_MODEL_DEFAULT = "deepseek-chat"
REASONER_MODEL_DEFAULT = "deepseek-reasoner"
RUNTIME_NS = "deepseek"  # RuntimeConfig key namespace (admin dashboard)


# --------------------------------------------------------------------------------------
# configuration (Bootstrap Store / Admin Dashboard — never .env)
# --------------------------------------------------------------------------------------

def _runtime_get(key: str, default: str) -> str:
    """Read a DeepSeek setting from the encrypted RuntimeConfig store.

    The Admin Dashboard writes these keys (Configuration → AI). No os.environ
    fallback by design: the operator console is the single source of truth.
    """
    try:
        from aether_shared import runtime_config

        val = runtime_config.get_config(f"{RUNTIME_NS}.{key}", None)
        if val in (None, ""):
            return default
        return str(val)
    except Exception:  # noqa: BLE001 — config store not migrated yet
        return default


def deepseek_key() -> str:
    """The DEEPSEEK_API_KEY from the Bootstrap Store / Admin Dashboard."""
    try:
        from aether_shared import runtime_config

        return (runtime_config.get_secret("DEEPSEEK_API_KEY", "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def ai_config() -> dict:
    return {
        "base_url": _runtime_get("base_url", getattr(settings, "DEEPSEEK_BASE_URL", "https://api.deepseek.com")),
        "chat_model": _runtime_get("chat_model", getattr(settings, "DEEPSEEK_CHAT_MODEL", CHAT_MODEL_DEFAULT)),
        "reasoner_model": _runtime_get("reasoner_model", getattr(settings, "DEEPSEEK_REASONER_MODEL", REASONER_MODEL_DEFAULT)),
        "temperature": float(_runtime_get("temperature", str(getattr(settings, "DEEPSEEK_TEMPERATURE", 0.3)))),
        "timeout": int(_runtime_get("timeout", str(getattr(settings, "DEEPSEEK_TIMEOUT", 120)))),
        "context_token_cap": int(getattr(settings, "AI_CONTEXT_TOKEN_CAP", 500)),
    }


def _client():
    from openai import OpenAI

    cfg = ai_config()
    key = deepseek_key()
    if not key:
        raise ApiError(
            503, "ai_unconfigured",
            "AI is not configured: set DEEPSEEK_API_KEY in the administrator panel "
            "(Configuration → AI). The assistant stays disabled until then.",
        )
    return OpenAI(api_key=key, base_url=cfg["base_url"].rstrip("/"), timeout=cfg["timeout"], max_retries=1)


# --------------------------------------------------------------------------------------
# chat completion (OpenAI-compatible wire format, tools included)
# --------------------------------------------------------------------------------------

def chat_completion(messages: list[dict], tools: list[dict] | None = None,
                    *, temperature: float | None = None, max_tokens: int | None = None,
                    response_format: dict | None = None, model: str | None = None) -> dict:
    """One chat completion on the fast variant (deepseek-chat).

    This is the DEFAULT entry point for every user-facing surface. Returns
    the OpenAI-shaped response dict ({"choices":[{"message":{...}}], "usage":…}).
    Raises ApiError(503/502) when the API is unreachable or errors.
    """
    cfg = ai_config()
    payload_kwargs: dict = {
        "model": model or cfg["chat_model"],
        "messages": messages,
        "temperature": cfg["temperature"] if temperature is None else temperature,
    }
    if max_tokens:
        payload_kwargs["max_tokens"] = max_tokens
    if tools:
        payload_kwargs["tools"] = tools
        payload_kwargs["tool_choice"] = "auto"
    if response_format:
        payload_kwargs["response_format"] = response_format
    try:
        resp = _client().chat.completions.create(**payload_kwargs)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("deepseek unreachable: %s", exc)
        raise ApiError(503, "ai_unavailable", "The AI service is not responding. Please try again shortly.") from exc
    data = resp.model_dump()
    # downstream code expects model on the envelope; OpenAI SDK provides it
    data.setdefault("model", payload_kwargs["model"])
    return data


def reasoner_completion(messages: list[dict], *, max_tokens: int | None = None) -> dict:
    """Deep-reasoning completion — INTERNAL USE ONLY (Customer Close agent,
    security-scan review). The reasoner does not accept tools or temperature
    controls; callers get chain-of-thought-backed final answers only.

    Never wire a user-facing surface to this — flash-model priority is a
    hard product rule (Directive 7).
    """
    cfg = ai_config()
    payload_kwargs: dict = {"model": cfg["reasoner_model"], "messages": messages}
    if max_tokens:
        payload_kwargs["max_tokens"] = max_tokens
    try:
        resp = _client().chat.completions.create(**payload_kwargs)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("deepseek reasoner unreachable: %s", exc)
        raise ApiError(503, "ai_unavailable", "The reasoning service is not responding. Please try again shortly.") from exc
    data = resp.model_dump()
    data.setdefault("model", payload_kwargs["model"])
    return data


def chat_text(messages: list[dict], *, temperature: float | None = None,
              max_tokens: int | None = None) -> str:
    """Small helper for non-tool, single-shot prompts (memory extraction,
    summaries, concierge NLU, intent classification). Returns plain text."""
    data = chat_completion(messages, tools=None, temperature=temperature, max_tokens=max_tokens)
    try:
        return (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError):  # malformed payload
        return ""


def reasoner_text(messages: list[dict], *, max_tokens: int | None = None) -> str:
    """Plain-text helper over the internal reasoner variant."""
    data = reasoner_completion(messages, max_tokens=max_tokens)
    try:
        return (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError):
        return ""


def extract_json(text: str) -> list | dict | None:
    """Best-effort JSON extraction from a model reply (handles fenced blocks,
    bare objects, arrays and trailing prose). Returns None when nothing
    parseable is found."""
    if not text:
        return None
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.startswith("json"):
            cleaned = cleaned[4:]
        cleaned = cleaned.strip()
    # direct parse (object or array)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, (dict, list)):
            return parsed
    except Exception:  # noqa: BLE001
        pass
    # first balanced {...} or [...] span
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        if start == -1:
            continue
        depth = 0
        end = -1
        for i in range(start, len(cleaned)):
            if cleaned[i] == opener:
                depth += 1
            elif cleaned[i] == closer:
                depth -= 1
                if depth == 0:
                    end = i
                    break
        if end != -1:
            try:
                return json.loads(cleaned[start:end + 1])
            except Exception:  # noqa: BLE001
                continue
    # last resort: repair a truncated object by closing open braces
    start = cleaned.find("{")
    if start != -1:
        frag = cleaned[start:]
        if '"content"' in frag and (frag.count("{") > frag.count("}")):
            frag = frag.rstrip().rstrip(",") + "}"
            try:
                return json.loads(frag)
            except Exception:  # noqa: BLE001
                pass
    return None


# --------------------------------------------------------------------------------------
# RAG plumbing — grounded context, pruning, token accounting
# --------------------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """Cheap token estimate (~4 chars/token) — used for caps and usage logs
    before provider usage numbers arrive."""
    return max(1, (len(text or "") + 3) // 4)


def prune_context(text: str, max_tokens: int | None = None) -> str:
    """Hard-cap retrieved context (Directive 7: ≤500 tokens) at sentence
    boundaries so prompts never balloon. Drops the tail first."""
    cap = max_tokens or ai_config()["context_token_cap"]
    text = (text or "").strip()
    if estimate_tokens(text) <= cap:
        return text
    budget = cap * 4
    clipped = text[:budget]
    # keep complete sentences where possible
    for sep in (". ", "\n", "; "):
        idx = clipped.rfind(sep)
        if idx > budget // 2:
            return clipped[: idx + 1].strip() + " …"
    return clipped.strip() + " …"


def build_grounded_messages(system_prompt: str, retrieved_chunks: list[str],
                            history: list[dict] | None = None, user_message: str = "",
                            *, context_token_cap: int | None = None) -> list[dict]:
    """Assemble a grounded prompt: system + pruned RAG context + history +
    user turn. Callers retrieve chunks from AiKnowledge / CcVault FIRST and
    pass them here — the AI stays anchored to live business data."""
    context = "\n\n".join(c.strip() for c in retrieved_chunks if c and c.strip())
    if context:
        context = prune_context(context, context_token_cap)
        system_prompt = (system_prompt.rstrip()
                         + "\n\nGROUNDED CONTEXT (retrieved from the live platform database — "
                           "use ONLY these facts for anything data-specific):\n" + context)
    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    for m in (history or [])[-20:]:
        if m.get("role") in ("user", "assistant") and m.get("content"):
            messages.append({"role": m["role"], "content": str(m["content"])[:6000]})
    if user_message:
        messages.append({"role": "user", "content": user_message[:8000]})
    return messages


# --------------------------------------------------------------------------------------
# embeddings — LOCAL deterministic vectors (no external embeddings API)
# --------------------------------------------------------------------------------------

def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]{2,}", (text or "").lower())


def embed(texts: list[str]) -> list[list[float]]:
    """L2-normalised LOCAL embedding vectors for a batch of texts.

    Deterministic hashed bag-of-words (unigrams + bigrams) — zero network
    cost, stable across restarts, and semantically useful enough for the
    two-stage retriever (SQL keyword pre-filter does the heavy lifting; the
    vector pass only re-ranks the candidate subset).
    """
    if not texts:
        return []
    out: list[list[float]] = []
    for text in texts:
        vec = [0.0] * EMBED_DIM
        tokens = _tokenize(text)
        for tok in tokens:
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            vec[h % EMBED_DIM] += 1.0
        for a, b in zip(tokens, tokens[1:]):  # bigrams add local ordering signal
            h = int(hashlib.md5((a + "_" + b).encode()).hexdigest(), 16)
            vec[h % EMBED_DIM] += 0.5
        out.append(_normalize(vec))
    return out


def cosine(a: list[float], b: list[float]) -> float:
    """Dot product of two unit vectors (embeddings are stored normalised)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def hash_fallback_vector(text: str, dim: int = EMBED_DIM) -> list[float]:
    """Deterministic single-text vector — SELF-CONTAINED (does not call
    embed()) so test doubles can patch embed without recursion."""
    vec = [0.0] * dim
    tokens = _tokenize(text)
    for tok in tokens:
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0
    for a, b in zip(tokens, tokens[1:]):
        h = int(hashlib.md5((a + "_" + b).encode()).hexdigest(), 16)
        vec[h % dim] += 0.5
    return _normalize(vec)


# --------------------------------------------------------------------------------------
# health / status probes (admin panel + /api/v1/ai/status)
# --------------------------------------------------------------------------------------

def server_models() -> list[dict]:
    """Models available on the DeepSeek account (GET /models)."""
    try:
        resp = _client().models.list()
        return [{"name": m.id, "size": 0} for m in resp.data]
    except Exception:  # noqa: BLE001 — API down / key missing
        return []


def ai_health() -> dict:
    """Cheap status probe used by the admin panel and /api/v1/ai/status."""
    cfg = ai_config()
    key_present = bool(deepseek_key())
    online = False
    models: list[str] = []
    if key_present:
        models_raw = server_models()
        models = [m["name"] for m in models_raw]
        online = bool(models)
    return {
        "provider": "deepseek",
        "external_api_key": True,
        "api_key_configured": key_present,
        "base_url": cfg["base_url"],
        "model": cfg["chat_model"] if online else None,
        "configured_model": cfg["chat_model"],
        "reasoner_model": cfg["reasoner_model"],
        "embed_provider": "local-hashed",
        "models_installed": models,
        "online": online,
    }
