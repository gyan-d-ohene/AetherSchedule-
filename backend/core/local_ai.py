"""Aether AI — the platform's OWN local model client. No external AI provider.

Every AI surface in the product (user assistant, Aether X, operator copilot,
concierge) speaks through this module. It talks exclusively to a LOCAL,
OpenAI-compatible inference server — Ollama by default — running open-weight
models downloaded on the operator's own hardware:

    AETHER_AI_BASE_URL        default http://127.0.0.1:11434 (Ollama)
    AETHER_AI_MODEL           default qwen2.5:0.5b-instruct  (fast, Apache-2.0)
    AETHER_AI_FALLBACK_MODELS comma list, default llama3.2:1b (also Apache-2.0)
    AETHER_AI_EMBED_MODEL     default nomic-embed-text (768-dim vectors)

Design rules:
  * There is NO remote AI credential anywhere in the platform. The base URL
    must point at a private/local host; remote endpoints are rejected unless
    AETHER_AI_ALLOW_REMOTE is explicitly enabled (off by default).
  * Model resolution is defensive: configured model first, then fallbacks,
    then anything installed on the server, so an operator can swap weights
    without touching code.
  * Tool calling uses the OpenAI-compatible `tools` format — Ollama, llama.cpp
    server, LM Studio and vLLM all implement it, which keeps the engine
    swappable with zero application-code changes.
  * Embeddings are L2-normalised 768-dim vectors (nomic-embed-text) used by
    apps.aetherai for deep memory and whole-database knowledge retrieval.
"""
from __future__ import annotations

import json
import logging
import math
from urllib.parse import urlparse

from django.conf import settings

from core.api import ApiError

log = logging.getLogger("aether.ai")

EMBED_DIM = 768  # nomic-embed-text


# --------------------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------------------

def ai_config() -> dict:
    return {
        "base_url": (getattr(settings, "AETHER_AI_BASE_URL", "") or "http://127.0.0.1:11434").rstrip("/"),
        "model": getattr(settings, "AETHER_AI_MODEL", "") or "qwen2.5:0.5b-instruct",
        "fallback_models": [
            m.strip() for m in (getattr(settings, "AETHER_AI_FALLBACK_MODELS", "") or "llama3.2:1b").split(",")
            if m.strip()
        ],
        "embed_model": getattr(settings, "AETHER_AI_EMBED_MODEL", "") or "nomic-embed-text",
        "temperature": float(getattr(settings, "AETHER_AI_TEMPERATURE", 0.3)),
        "timeout": int(getattr(settings, "AETHER_AI_TIMEOUT", 120)),
        "allow_remote": bool(getattr(settings, "AETHER_AI_ALLOW_REMOTE", False)),
    }


def _validate_local_url(base: str) -> None:
    """Guard: the platform must never ship workloads to a remote AI provider."""
    host = urlparse(base).hostname or ""
    if getattr(settings, "AETHER_AI_ALLOW_REMOTE", False):
        return
    local = ("127.0.0.1", "localhost", "0.0.0.0", "::1", "ollama",
             "llamacpp", "llama.cpp", "vllm", "aether-ai", "host.docker.internal")
    if host not in local and not (host.endswith(".local") or host.startswith("192.168.")
                                  or host.startswith("10.") or host.startswith("172.")):
        raise ApiError(500, "ai_remote_blocked",
                       f"AETHER_AI_BASE_URL must be a local/private inference host, got {host!r}. "
                       "Set AETHER_AI_ALLOW_REMOTE=true only if you really own that endpoint.")


# --------------------------------------------------------------------------------------
# server surface
# --------------------------------------------------------------------------------------

def server_models() -> list[dict]:
    """Installed models on the local inference server (Ollama /api/tags)."""
    import httpx

    cfg = ai_config()
    try:
        resp = httpx.get(f"{cfg['base_url']}/api/tags", timeout=4)
        resp.raise_for_status()
        return [
            {"name": m.get("name", ""), "size": m.get("size", 0)}
            for m in (resp.json().get("models") or [])
        ]
    except Exception:  # noqa: BLE001 — server down / non-Ollama server
        return []


def resolve_model() -> str:
    """Pick the best actually-installed model (configured -> fallbacks -> any)."""
    cfg = ai_config()
    installed = {m["name"] for m in server_models()}
    # Ollama sometimes reports ":latest" suffixed names — match on prefix too
    def _have(name: str) -> bool:
        if name in installed:
            return True
        return any(i.startswith(name.split(":")[0] + ":") for i in installed)
    if cfg["model"] and _have(cfg["model"]):
        return cfg["model"]
    for cand in cfg["fallback_models"]:
        if _have(cand):
            return cand
    if installed:
        # prefer a chat-capable model: skip obvious embed-only entries
        chat_like = [i for i in sorted(installed) if "embed" not in i.lower()]
        return chat_like[0] if chat_like else sorted(installed)[0]
    raise ApiError(503, "ai_unavailable",
                   "The local Aether AI model is not reachable or no model is installed. "
                   "Start Ollama and run: ollama pull " + cfg["model"])


def ai_health() -> dict:
    """Cheap status probe used by the admin panel and /api/v1/ai/status."""
    cfg = ai_config()
    models = server_models()
    try:
        model = resolve_model() if models else None
        ok = bool(models)
    except ApiError:
        model, ok = None, False
    return {
        "provider": "aether-local",
        "external_api_key": False,
        "base_url": cfg["base_url"],
        "model": model,
        "configured_model": cfg["model"],
        "embed_model": cfg["embed_model"],
        "models_installed": [m["name"] for m in models],
        "online": ok,
    }


# --------------------------------------------------------------------------------------
# chat completion (OpenAI-compatible wire format, tools included)
# --------------------------------------------------------------------------------------

def chat_completion(messages: list[dict], tools: list[dict] | None = None,
                    *, temperature: float | None = None, max_tokens: int | None = None,
                    response_format: dict | None = None) -> dict:
    """One chat completion against the local model.

    Returns the OpenAI-shaped response dict ({"choices":[{"message":{...}}]}).
    Raises ApiError(503, "ai_unavailable") when the local server is down.
    """
    import httpx

    cfg = ai_config()
    _validate_local_url(cfg["base_url"])
    model = resolve_model()
    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": cfg["temperature"] if temperature is None else temperature,
    }
    if max_tokens:
        payload["max_tokens"] = max_tokens
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if response_format:
        payload["response_format"] = response_format
    try:
        resp = httpx.post(
            f"{cfg['base_url']}/v1/chat/completions",
            json=payload,
            timeout=cfg["timeout"],
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("aether_ai unreachable: %s", exc)
        raise ApiError(503, "ai_unavailable", "The local Aether AI service is not responding.") from exc
    if resp.status_code >= 400:
        raise ApiError(502, "ai_model_error", f"Local model error {resp.status_code}: {resp.text[:300]}")
    return resp.json()


def chat_text(messages: list[dict], *, temperature: float | None = None,
              max_tokens: int | None = None) -> str:
    """Small helper for non-tool, single-shot prompts (memory extraction,
    summaries, concierge NLU). Returns plain text."""
    data = chat_completion(messages, tools=None, temperature=temperature, max_tokens=max_tokens)
    try:
        return (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError):  # malformed server payload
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
# embeddings
# --------------------------------------------------------------------------------------

def _normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def embed(texts: list[str]) -> list[list[float]]:
    """L2-normalised embedding vectors for a batch of texts."""
    import httpx

    if not texts:
        return []
    cfg = ai_config()
    _validate_local_url(cfg["base_url"])
    try:
        resp = httpx.post(
            f"{cfg['base_url']}/api/embed",
            json={"model": cfg["embed_model"], "input": texts},
            timeout=cfg["timeout"],
        )
        resp.raise_for_status()
        raw = resp.json().get("embeddings")
        if raw:
            return [_normalize(v) for v in raw]
        raise ValueError("empty embeddings payload")
    except Exception:  # noqa: BLE001 — try the OpenAI-compatible route
        try:
            resp = httpx.post(
                f"{cfg['base_url']}/v1/embeddings",
                json={"model": cfg["embed_model"], "input": texts},
                timeout=cfg["timeout"],
            )
            resp.raise_for_status()
            data = sorted(resp.json().get("data", []), key=lambda d: d.get("index", 0))
            return [_normalize(d["embedding"]) for d in data]
        except Exception as exc:  # noqa: BLE001
            log.warning("aether_ai embed failed: %s", exc)
            raise ApiError(503, "ai_embed_unavailable",
                           "Local embedding model is not available (ollama pull " + cfg["embed_model"] + ").") from exc


def cosine(a: list[float], b: list[float]) -> float:
    """Dot product of two unit vectors (embeddings are stored normalised)."""
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def hash_fallback_vector(text: str, dim: int = EMBED_DIM) -> list[float]:
    """Deterministic pseudo-embedding used ONLY when the local embed model is
    offline — keeps memory/knowledge retrieval functional (bag-of-words
    hashing) with clearly degraded semantics instead of hard-failing."""
    import hashlib

    vec = [0.0] * dim
    for token in (text.lower().split()):
        h = int(hashlib.md5(token.encode()).hexdigest(), 16)
        vec[h % dim] += 1.0
    return _normalize(vec)


# --------------------------------------------------------------------------------------
# tool registry — every OSS integration exposed as a callable AI tool
# --------------------------------------------------------------------------------------
# Apps register their tools at boot (apps.<app>.registry). The registry is the
# single place where tools are declared (OpenAI function schema), dispatched
# and audited — local_ai stays the one module every AI surface talks through.
#
#   @register_tool(kind="read", description="...")
#   def scout_discover(args: dict, context: dict) -> dict: ...
#
# Tools receive (args, context) and MUST return a JSON-serializable dict.
# A tool failure returns {"ok": False, "error": ...} to the model instead of
# raising — a broken integration degrades the conversation, never crashes it.
# --------------------------------------------------------------------------------------

_TOOL_REGISTRY: dict[str, dict] = {}


def register_tool(name: str, *, description: str = "", kind: str = "read",
                  args_schema: dict | None = None, required: list[str] | None = None):
    """Class-style decorator registering a callable as an AI tool.

    kind: read | write | danger (danger tools require explicit confirmation in
    the calling surface; the registry only labels them).
    """
    def decorator(fn):
        _TOOL_REGISTRY[name] = {
            "name": name, "fn": fn, "kind": kind, "description": description,
            "args_schema": args_schema or {}, "required": required or [],
        }
        return fn
    return decorator


def tool_defs(*, kinds: list[str] | None = None) -> list[dict]:
    """OpenAI-compatible `tools` payload for all (or selected kinds of) tools."""
    out = []
    for tool in sorted(_TOOL_REGISTRY.values(), key=lambda t: t["name"]):
        if kinds and tool["kind"] not in kinds:
            continue
        properties = {k: {"type": v} for k, v in tool["args_schema"].items()} \
            if isinstance(tool["args_schema"], dict) else {}
        out.append({
            "type": "function",
            "function": {
                "name": tool["name"], "description": tool["description"],
                "parameters": {"type": "object", "properties": properties,
                               "required": tool["required"]},
            },
        })
    return out


def registry_snapshot() -> list[dict]:
    """Registry introspection for the admin console / status endpoints."""
    return [{"name": t["name"], "kind": t["kind"], "description": t["description"],
             "module": getattr(t["fn"], "__module__", "?"),
             "function": getattr(t["fn"], "__name__", "?")}
            for t in sorted(_TOOL_REGISTRY.values(), key=lambda t: t["name"])]


def execute_tool(name: str, args: dict | None = None, context: dict | None = None) -> dict:
    """Dispatch one registered tool. Failures degrade into the payload."""
    tool = _TOOL_REGISTRY.get(name)
    if tool is None:
        return {"ok": False, "error": f"unknown tool: {name}"}
    try:
        result = tool["fn"](dict(args or {}), dict(context or {}))
        if not isinstance(result, dict):
            result = {"ok": bool(result), "result": result}
        result.setdefault("ok", True)
        return result
    except Exception as exc:  # noqa: BLE001 — tool isolation: report, don't raise
        log.warning("tool %s failed: %s", name, exc)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "tool": name}


# --------------------------------------------------------------------------------------
# vision — Qwen2.5-VL / multimodal image understanding on the local server
# --------------------------------------------------------------------------------------

VL_MODEL_FALLBACKS = ["qwen2.5-vl:7b", "llava:13b", "llava:7b", "moondream"]


def resolve_vl_model() -> str | None:
    """Best installed vision-language model (configured -> fallbacks -> None)."""
    cfg = ai_config()
    configured = str(getattr(settings, "AETHER_AI_VL_MODEL", "") or "").strip()
    installed = {m["name"] for m in server_models()}
    candidates = ([configured] if configured else []) + VL_MODEL_FALLBACKS
    for cand in candidates:
        if not cand:
            continue
        if cand in installed:
            return cand
        if any(i.startswith(cand.split(":")[0] + ":") for i in installed):
            return cand
    return None


def vision_completion(image_path: str | None = None, prompt: str = "",
                      *, image_b64: str | None = None, max_tokens: int = 400) -> dict:
    """One vision turn against the local VL model (Ollama /v1/chat/completions
    with an image_url message part). Returns {"description","next_action",...}
    shaped only by the model itself — callers parse defensively.

    Raises ApiError(503) when no VL model is installed / server unreachable —
    callers (operator SDK, scout OCR) are expected to degrade.
    """
    import base64
    import mimetypes

    import httpx

    cfg = ai_config()
    _validate_local_url(cfg["base_url"])
    model = resolve_vl_model()
    if not model:
        raise ApiError(503, "ai_vision_unavailable",
                       "No vision model is installed. Run: ollama pull qwen2.5-vl:7b")
    if image_b64 is None and image_path:
        with open(image_path, "rb") as fh:
            image_b64 = base64.b64encode(fh.read()).decode()
    if not image_b64:
        raise ApiError(400, "ai_vision_no_image", "No image provided.")
    mime = mimetypes.guess_type(image_path or "x.png")[0] or "image/png"
    payload = {
        "model": model,
        "messages": [{
            "role": "user",
            "content": prompt or "Describe this screenshot.",
            "images": [image_b64],
        }],
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "stream": False,
    }
    try:
        resp = httpx.post(f"{cfg['base_url']}/v1/chat/completions", json=payload,
                          timeout=cfg["timeout"])
    except Exception as exc:  # noqa: BLE001
        raise ApiError(503, "ai_unavailable", "Local vision model is not responding.") from exc
    if resp.status_code >= 400:
        raise ApiError(502, "ai_model_error", f"VL model error {resp.status_code}: {resp.text[:300]}")
    data = resp.json()
    try:
        text = (data["choices"][0]["message"].get("content") or "").strip()
    except (KeyError, IndexError):
        text = ""
    out = {"model": model, "raw": text}
    parsed = extract_json(text)
    if isinstance(parsed, dict):
        out.update(parsed)  # structured replies (operator SDK) surface directly
    return out


# --------------------------------------------------------------------------------------
# full-cycle simulation helper (offline-capable)
# --------------------------------------------------------------------------------------

def model_inventory() -> dict:
    """Which of the four compose-pulled models are actually installed — used
    by the smoke script and /api/v1/cc/status to verify the docker auto-pull."""
    installed = {m["name"] for m in server_models()}
    wanted = {
        "logic": getattr(settings, "AETHER_AI_MODEL", "") or "qwen2.5:7b-instruct",
        "vision": str(getattr(settings, "AETHER_AI_VL_MODEL", "") or "qwen2.5-vl:7b"),
        "psych": "llama3:8b-instruct-fp16",
        "embed": getattr(settings, "AETHER_AI_EMBED_MODEL", "") or "nomic-embed-text",
    }
    def _present(name: str) -> bool:
        return name in installed or any(i.startswith(name.split(":")[0] + ":") for i in installed)
    return {role: {"wanted": name, "installed": _present(name)} for role, name in wanted.items()}
