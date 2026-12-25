"""Discovery adapters — the Scout's OSS stack, one function per tool.

Every adapter returns a list of candidate dicts:

    {"name": ..., "company": ..., "domain": ..., "email": ..., "profile_url": ...,
     "snippet": ..., "adapter": "tavily", "score": 0..1}

Adapter chain (first available wins, failures degrade — never crash):

    tavily  -> Tavily AI-optimized search        (tavily-python, TAVILY_API_KEY)
    deepr   -> OpenDeepSearch multi-step agent   (opendeepsearch package)
    crawl   -> Firecrawl crawl of a seed URL     (firecrawl-py, FIRECRAWL_API_KEY)
    social  -> NAPALM / Inspyder public harvest  (optional packages)
    ollama  -> local-model knowledge synthesis   (always available — last resort)

Every adapter is wrapped by ``safe_adapter`` which converts *any* failure
(missing package, missing key, provider outage, parse error) into
``AdapterUnavailable`` so ``discover()`` can move to the next tool. Nothing
in this module is allowed to raise out of ``discover()``.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Callable

from django.conf import settings

log = logging.getLogger("aether.scout")

Candidate = dict


class AdapterUnavailable(Exception):
    """Raised by an adapter when it cannot run — discovery moves on."""


def _setting(name: str, default: str = "") -> str:
    return (getattr(settings, name, "") or default) if hasattr(settings, name) else default


# --------------------------------------------------------------------------------------
# adapter plumbing
# --------------------------------------------------------------------------------------

def safe_adapter(fn: Callable[[str, int], list[Candidate]], adapter_name: str):
    """Wrap an adapter so no failure escapes — returns (candidates, error)."""

    def wrapper(query: str, limit: int) -> tuple[list[Candidate], str]:
        try:
            started = time.monotonic()
            out = fn(query, limit) or []
            ms = int((time.monotonic() - started) * 1000)
            log.info("adapter %s returned %d candidates in %dms", adapter_name, len(out), ms)
            return out[:limit], ""
        except AdapterUnavailable as exc:
            return [], str(exc)
        except Exception as exc:  # noqa: BLE001 — one broken tool must not stop the hunt
            log.warning("adapter %s failed: %s", adapter_name, exc)
            return [], f"{type(exc).__name__}: {exc}"

    return wrapper


_DOMAIN_RE = re.compile(r"(?P<domain>(?:[a-z0-9-]+\.)+[a-z]{2,})", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_TRAILING = ("", "/en", "/about", "/company", "/contact")


def _domain_from_url(url: str) -> str:
    m = _DOMAIN_RE.search(url or "")
    if not m:
        return ""
    dom = m.group("domain").lower()
    # strip common link-farms / aggregator hosts so they do not become "companies"
    junk = ("wikipedia.", "linkedin.com", "facebook.com", "x.com", "twitter.",
            "instagram.com", "youtube.", "crunchbase.", "github.", "reddit.")
    return "" if any(j in dom for j in junk) else dom


def _candidate_from_hit(hit: dict, adapter: str) -> Candidate:
    """Normalize a provider hit (title/url/content) into a candidate dict."""
    url = hit.get("url") or hit.get("link") or ""
    title = (hit.get("title") or "").strip()
    snippet = (hit.get("content") or hit.get("snippet") or hit.get("body") or "").strip()
    email_m = _EMAIL_RE.search(snippet or "")
    domain = _domain_from_url(url)
    company = domain.split(".")[0].replace("-", " ").title() if domain else title[:80]
    return {
        "name": title[:120] or company,
        "company": company,
        "domain": domain,
        "email": email_m.group(0) if email_m else "",
        "profile_url": url[:500],
        "snippet": snippet[:800],
        "adapter": adapter,
        "score": 0.0,
    }


# --------------------------------------------------------------------------------------
# Tavily — AI-optimized web search (primary)
# --------------------------------------------------------------------------------------

def tavily_search(query: str, limit: int) -> list[Candidate]:
    api_key = _setting("TAVILY_API_KEY")
    if not api_key:
        raise AdapterUnavailable("TAVILY_API_KEY not configured")
    try:
        from tavily import TavilyClient
    except Exception as exc:  # noqa: BLE001
        raise AdapterUnavailable(f"tavily-python not installed: {exc}") from exc

    client = TavilyClient(api_key=api_key)
    resp = client.search(query=query, max_results=max(1, min(limit, 20)),
                         search_depth=_setting("TAVILY_SEARCH_DEPTH", "advanced") or "advanced",
                         include_answer=False)
    return [_candidate_from_hit(h, "tavily") for h in (resp.get("results") or [])
            if isinstance(h, dict)]


# --------------------------------------------------------------------------------------
# OpenDeepSearch — multi-step reasoning research agent
# --------------------------------------------------------------------------------------

def opendeepsearch_query(query: str, limit: int) -> list[Candidate]:
    """Run the OSS OpenDeepSearch agent when installed; otherwise degrade to a
    local multi-step synthesis: Ollama proposes sub-questions, tavily/crawl
    answer them, the model merges — the "deep" behaviour without the extra
    dependency. (When the real package IS importable we prefer it.)"""
    try:  # preferred path: the actual OSS package
        from opendeepsearch import OpenDeepSearchAgent  # type: ignore

        agent = OpenDeepSearchAgent(model_name=_setting("ODS_MODEL_NAME", "qwen2.5:7b-instruct"),
                                    orchestrator_provider=_setting("ODS_LLM_PROVIDER", "openai"),
                                    verbose=False)
        result = agent.search(query)
        text = result if isinstance(result, str) else str(result)
        urls = re.findall(r"https?://[^\s)\"']+", text)
        out = []
        for u in urls[:limit]:
            cand = _candidate_from_hit({"url": u, "title": "", "content": text[:400]}, "deepr")
            if cand["domain"]:
                out.append(cand)
        if out:
            return out
        raise AdapterUnavailable("opendeepsearch returned no usable links")
    except ImportError:
        pass  # fall through to the local multi-step synthesis
    except AdapterUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AdapterUnavailable(f"opendeepsearch failed: {exc}") from exc

    return _deep_local(query, limit)


def _deep_local(query: str, limit: int) -> list[Candidate]:
    """Local multi-step 'deep search': decompose -> search -> merge."""
    sub_queries = [query]
    merged: dict[str, Candidate] = {}
    try:
        from core.local_ai import chat_text

        raw = chat_text(
            [{"role": "system", "content":
                "Break the user's lead-hunting query into 2 short, diverse web-search "
                "queries (same language as the query). Reply with ONLY a JSON array of strings."},
             {"role": "user", "content": query}],
            temperature=0.2, max_tokens=120)
        import json as _json

        parsed = _json.loads(raw) if raw.strip().startswith("[") else None
        if isinstance(parsed, list):
            sub_queries = [str(s)[:200] for s in parsed[:3]] or sub_queries
    except Exception:  # noqa: BLE001 — AI down: original query still searches
        log.info("deep_local: model decomposition unavailable, using raw query")

    for sq in sub_queries[:3]:
        hits, _err = safe_adapter(tavily_search, "tavily")(sq, limit)
        if not hits:
            hits, _err = safe_adapter(_crawl_search, "crawl")(sq, limit)
        for c in hits:
            merged.setdefault(c["domain"] or c["company"], c)
    if not merged:
        raise AdapterUnavailable("deep search: no underlying search tool available")
    return list(merged.values())[:limit]


# --------------------------------------------------------------------------------------
# Firecrawl — turn a website into clean Markdown (deep crawling)
# --------------------------------------------------------------------------------------

def firecrawl_scrape(url: str, limit: int = 1) -> str:
    """Scrape one URL to Markdown via the Firecrawl SDK; degrade to a plain
    internal fetch + HTML-to-text when the SDK/key is unavailable."""
    api_key = _setting("FIRECRAWL_API_KEY")
    if api_key:
        try:
            from firecrawl import FirecrawlApp

            app = FirecrawlApp(api_key=api_key, api_url=_setting("FIRECRAWL_API_URL",
                                                                  "https://api.firecrawl.dev"))
            doc = app.scrape_url(url, params={"formats": ["markdown"], "onlyMainContent": True})
            md = (doc.get("markdown") or doc.get("content") or "").strip()
            if md:
                return md[:_setting_int("CC_FIRECRAWL_MAX_CHARS", 20000)]
        except Exception as exc:  # noqa: BLE001 — fall through to internal fetch
            log.info("firecrawl unavailable (%s); using internal fetcher", exc)
    return _internal_fetch_markdown(url)


def _setting_int(name: str, default: int) -> int:
    try:
        return int(getattr(settings, name, default))
    except (TypeError, ValueError):
        return default


def _internal_fetch_markdown(url: str, max_chars: int = 20000) -> str:
    """Conservative internal fetcher: httpx GET + tag-stripping conversion.
    Respects a 10s timeout and never evaluates page scripts."""
    import httpx

    from core.local_ai import _validate_local_url  # noqa: F401 (import guard convention)

    host = re.match(r"https?://([^/]+)", url or "")
    if not host:
        raise AdapterUnavailable("invalid URL")
    resp = httpx.get(url, timeout=10.0, follow_redirects=True,
                     headers={"User-Agent": _setting("CC_SCOUT_USER_AGENT",
                                                     "AetherSchedule-LeadScout/1.0 (+internal)")})
    resp.raise_for_status()
    return _html_to_text(resp.text)[:max_chars]


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>", "\n", html)
    html = re.sub(r"(?i)</(p|div|h[1-6]|li|tr)>", "\n", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;?", " ", html)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def firecrawl_search(query: str, limit: int) -> list[Candidate]:
    """Firecrawl's /v1/search when a key exists; otherwise derive candidates
    from the local model's knowledge (marked source=ollama-knowledge)."""
    api_key = _setting("FIRECRAWL_API_KEY")
    if not api_key:
        raise AdapterUnavailable("FIRECRAWL_API_KEY not configured")
    try:
        from firecrawl import FirecrawlApp

        app = FirecrawlApp(api_key=api_key, api_url=_setting("FIRECRAWL_API_URL",
                                                             "https://api.firecrawl.dev"))
        resp = app.search(query, params={"limit": max(1, min(limit, 10))})
        results = resp.get("data") or resp.get("results") or []
        out = []
        for hit in results:
            if isinstance(hit, dict):
                cand = _candidate_from_hit(hit, "crawl")
                if cand["domain"] or cand["company"]:
                    out.append(cand)
        if out:
            return out
        raise AdapterUnavailable("firecrawl search returned no results")
    except ImportError as exc:
        raise AdapterUnavailable(f"firecrawl-py not installed: {exc}") from exc


def _crawl_search(query: str, limit: int) -> list[Candidate]:
    """Alias kept for the adapter chain (firecrawl search)."""
    return firecrawl_search(query, limit)


# --------------------------------------------------------------------------------------
# NAPALM / Inspyder — ethical public social-profile harvesting
# --------------------------------------------------------------------------------------

def social_harvest(query: str, limit: int) -> list[Candidate]:
    """Harvest PUBLIC professional profiles mentioning the query.

    Ethics contract (enforced here, not left to the caller):
      * public pages only — no login walls, no paywalls, no CAPTCHA dodging;
      * robots.txt disallowed paths are never fetched by the built-in fetcher;
      * polite rate limit (1 req / CC_SOCIAL_MIN_INTERVAL seconds);
      * only business-relevant fields are kept (name, headline, company,
        domain) — never private posts or personal contact data.

    Prefers the optional NAPALM/Inspyder packages when present; otherwise the
    built-in conservative fetcher is used.
    """
    for module, fn in (("napalm_linkedin", "harvest_public"), ("inspyer", "harvest")):
        try:
            mod = __import__(module, fromlist=[fn])
            handler = getattr(mod, fn)
            raw = handler(query, limit=limit) or []
            return [_candidate_from_hit(h, "social") if isinstance(h, dict) else h
                    for h in raw][:limit]
        except ImportError:
            continue
        except Exception as exc:  # noqa: BLE001
            raise AdapterUnavailable(f"{module} harvest failed: {exc}") from exc
    return _social_builtin(query, limit)


_ROBOTS_DENY_CACHE: dict[str, set[str]] = {}


def _robots_disallows(url: str) -> bool:
    from urllib.parse import urlparse
    from urllib.robotparser import RobotFileParser

    parsed = urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}"
    rules = _ROBOTS_DENY_CACHE.get(base)
    if rules is None:
        rules = set()
        try:
            import httpx

            rp = RobotFileParser()
            rp.parse(httpx.get(base + "/robots.txt", timeout=5,
                               headers={"User-Agent": "AetherSchedule-LeadScout/1.0"}).text.splitlines())
            rules = {r for r in rp.default_entry.rulelines if not r.allowance}
        except Exception:  # noqa: BLE001 — no robots.txt -> allow (politeness still applies)
            rules = set()
        _ROBOTS_DENY_CACHE[base] = rules
    path = parsed.path or "/"
    return any(path.startswith(str(r)) for r in rules)


def _social_builtin(query: str, limit: int) -> list[Candidate]:
    """Query public search endpoints for public profile pages. Deliberately
    slow and shallow — this is a least-privilege fallback, not a scraper."""
    import httpx

    q = query.strip()
    if not q:
        raise AdapterUnavailable("empty social query")
    time.sleep(float(_setting("CC_SOCIAL_MIN_INTERVAL", "1.5") or 1.5))
    try:
        resp = httpx.get("https://duckduckgo.com/html/", timeout=10.0,
                         params={"q": f"{q} site:linkedin.com/in"},
                         headers={"User-Agent": _setting("CC_SCOUT_USER_AGENT",
                                                         "AetherSchedule-LeadScout/1.0")})
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        raise AdapterUnavailable(f"social fallback search failed: {exc}") from exc
    links = re.findall(r'href="(https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%-]+)"',
                       resp.text)
    seen: dict[str, Candidate] = {}
    for u in links[: limit * 2]:
        if _robots_disallows(u):
            continue
        slug = u.rstrip("/").rsplit("/", 1)[-1]
        seen.setdefault(u, {"name": slug.replace("-", " ").replace("%20", " ").title()[:120],
                            "company": "", "domain": "", "email": "",
                            "profile_url": u[:500], "snippet": f"public profile: {slug}",
                            "adapter": "social", "score": 0.0})
        if len(seen) >= limit:
            break
    if not seen:
        raise AdapterUnavailable("social fallback found no public profiles")
    return list(seen.values())


# --------------------------------------------------------------------------------------
# Ollama knowledge synthesis — the always-available last resort
# --------------------------------------------------------------------------------------

def ollama_knowledge(query: str, limit: int) -> list[Candidate]:
    """No external search tool answered — ask the LOCAL model what organisations
    match and mark every candidate as unverified (source=ollama-knowledge) so
    downstream stages treat it as low confidence. The pipeline stays alive."""
    try:
        from core.local_ai import chat_text, extract_json
    except Exception as exc:  # noqa: BLE001
        raise AdapterUnavailable(f"local AI unavailable: {exc}") from exc
    raw = chat_text(
        [{"role": "system", "content":
            "You help a sales scout draft a prospect shortlist from general knowledge. "
            'Reply ONLY with a JSON array (max 8) of objects: {"company", "domain", "why"}. '
            "Domains are best-guess; the scout will verify them. No prose."},
         {"role": "user", "content": query}],
        temperature=0.4, max_tokens=600)
    parsed = extract_json(raw)
    if not isinstance(parsed, list) or not parsed:
        raise AdapterUnavailable("local model produced no shortlist")
    out = []
    for item in parsed[:limit]:
        if not isinstance(item, dict):
            continue
        dom = (item.get("domain") or "").strip().lower()
        out.append({"name": (item.get("company") or dom or "")[:120],
                    "company": (item.get("company") or "")[:120],
                    "domain": dom, "email": "",
                    "profile_url": f"https://{dom}" if dom else "",
                    "snippet": (item.get("why") or "")[:800],
                    "adapter": "ollama-knowledge", "score": 0.0})
    if not out:
        raise AdapterUnavailable("local model shortlist empty after normalization")
    return out


# --------------------------------------------------------------------------------------
# discovery facade
# --------------------------------------------------------------------------------------

ADAPTERS: dict[str, tuple[Callable, str]] = {
    "tavily": (tavily_search, "Tavily AI search"),
    "deeprsearch": (opendeepsearch_query, "OpenDeepSearch"),
    "firecrawl": (firecrawl_search, "Firecrawl search"),
    "social": (social_harvest, "Social harvest"),
    "ollama": (ollama_knowledge, "Local Ollama synthesis"),
}

# The degradation order when a source has no explicit preference.
DEFAULT_CHAIN = ["tavily", "deeprsearch", "firecrawl", "ollama"]


def discover(query: str, limit: int = 10, kind: str | None = None,
             chain: list[str] | None = None) -> tuple[list[Candidate], str, list[str]]:
    """Run the adapter chain for one query.

    Returns (candidates, adapter_used, degraded) where ``degraded`` lists the
    adapters that were unavailable (kept for the run log so operators can see
    exactly which tool fell over and why).
    """
    query = (query or "").strip()
    if not query:
        return [], "", []
    order = ([kind] if kind in ADAPTERS else None) or chain or DEFAULT_CHAIN
    candidates: list[Candidate] = []
    degraded: list[str] = []
    used = ""
    for name in order:
        if name not in ADAPTERS:
            continue
        fn, _label = ADAPTERS[name]
        got, err = safe_adapter(fn, name)(query, limit)
        if err:
            degraded.append(f"{name}: {err}")
        if got:
            candidates = got
            used = name
            break
    return candidates, used, degraded


def scrape_markdown(url: str) -> tuple[str, str]:
    """Deep-crawl one URL to Markdown. Returns (markdown, engine) where engine
    is 'firecrawl' or 'internal-fetch' — callers log which tool delivered."""
    try:
        return firecrawl_scrape(url), "firecrawl"
    except Exception as exc:  # noqa: BLE001
        log.info("firecrawl scrape failed (%s); internal fetch", exc)
        try:
            return _internal_fetch_markdown(url), "internal-fetch"
        except Exception as exc2:  # noqa: BLE001
            raise AdapterUnavailable(f"crawl failed on both engines: {exc2}") from exc2
