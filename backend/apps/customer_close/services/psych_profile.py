"""psych_profile — the Sales Psychologist's sentiment + intent engine.

Real-time analysis of lead messages using the OSS psychology stack:

  * VADER (vaderSentiment)   — social-media-tuned sentiment, compound score
  * TextBlob                 — polarity + subjectivity
  * fallback lexicon         — a small built-in sentiment/intent scorer that
                               keeps the engine alive when neither package is
                               installed (the modularity contract again)
  * local Ollama model       — optional intent refinement, only when reachable
                               (best-effort, never blocking)

Every analysis produces a CC_PsychMetrics snapshot: sentiment, intent
taxonomy, urgency/trust/authority/price-sensitivity indexes and a Cialdini
persuasion plan (via services.persuasion). The whole path is deterministic
when the AI is offline, so tests run fully offline.
"""
from __future__ import annotations

import logging
import re

from aether_shared.utils import utcnow

from apps.customer_close.models import CC_Lead, CC_PsychMetrics
from apps.customer_close.services.persuasion import plan_persuasion

log = logging.getLogger("aether.cc.psych")

# --------------------------------------------------------------------------------------
# intent taxonomy (regex-first, AI-refined when available)
# --------------------------------------------------------------------------------------

INTENT_PATTERNS: dict[str, list[str]] = {
    "pricing": [r"\bprice", r"\bcost", r"\bquote", r"\bdiscount", r"\bhow much", r"\brate",
                r"\bpricing", r"\bpricing\b", r"\bproposa", r"\bquote\b"],
    "objection": [r"\bbut\b", r"\bhowever\b", r"\btoo expensive", r"\bconcern", r"\bworried",
                  r"\bskeptical", r"\bdoubt", r"\bnot sure", r"\bhesitan"],
    "buying_signal": [r"\bready to", r"\bsign", r"\bcontract", r"\bstart next", r"\bwhen can",
                      r"\bmove forward", r"\blet's do", r"\bwe want", r"\bpurchase", r"\border"],
    "competitor": [r"\bcompetitor", r"\bversus\b", r"\bvs\.?\b", r"\balternative",
                   r"\bswitch from", r"\bcurrently using", r"\bcompare"],
    "urgency": [r"\burgent", r"\basap", r"\bthis week", r"\btomorrow", r"\bdeadline",
                r"\bimmediately", r"\bright away", r"\bmonth end", r"\bquarter"],
    "trust_building": [r"\breference", r"\bcase stud", r"\btestimonial", r"\bsecurity",
                       r"\bsla\b", r"\bcompliance", r"\bgdpr", r"\bcertif", r"\breliable"],
    "scheduling": [r"\bmeeting", r"\bcall\b", r"\bdemo\b", r"\bcalendar", r"\bschedule",
                   r"\bavailability", r"\bbook\b", r"\btimeslot"],
    "information": [r"\bhow does", r"\bwhat is", r"\bcan you", r"\bexplain", r"\bdetails",
                    r"\bmore about", r"\bfeature"],
}

_URGENCY_WORDS = ["urgent", "asap", "immediately", "deadline", "today", "tomorrow",
                  "this week", "month end", "quick", "hurry", "critical", "now"]
_TRUST_WORDS = ["case study", "reference", "testimonial", "sla", "compliance", "certified",
                "security", "gdpr", "reliable", "guarantee", "review", "trust"]
_PRICE_WORDS = ["expensive", "cheap", "discount", "budget", "price", "cost", "afford",
                "cheaper", "quote", "reduce"]

_POSITIVE = {"great", "good", "love", "perfect", "excellent", "interested", "impressive",
             "thanks", "thank", "awesome", "fantastic", "helpful", "glad", "happy", "yes"}
_NEGATIVE = {"bad", "terrible", "hate", "awful", "disappointed", "concern", "worried",
             "problem", "issue", "frustrated", "annoyed", "expensive", "confusing", "no", "not"}

_SENT_SPLIT = re.compile(r"[.!?;\n]+")
_Q_RE = re.compile(r"\?")

# Try the OSS engines once per process; absence flips to the fallback path.
try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer  # type: ignore

    _VADER = SentimentIntensityAnalyzer()
except Exception:  # noqa: BLE001
    _VADER = None
try:
    from textblob import TextBlob  # type: ignore
except Exception:  # noqa: BLE001
    TextBlob = None  # type: ignore[assignment,misc]


def engines_available() -> dict:
    return {
        "vader": _VADER is not None,
        "textblob": TextBlob is not None,
        "fallback_lexicon": True,
        "local_model_refine": True,  # attempted opportunistically; degrades silently
    }


# --------------------------------------------------------------------------------------
# per-text analysis
# --------------------------------------------------------------------------------------

def _lexicon_sentiment(text: str) -> dict:
    """Built-in mini-lexicon scorer — deterministic, dependency-free."""
    words = re.findall(r"[a-z']+", text.lower())
    pos = sum(1 for w in words if w in _POSITIVE)
    neg = sum(1 for w in words if w in _NEGATIVE)
    excl = text.count("!")
    total = max(1, len(words))
    raw = (pos - neg) / total + (0.15 if excl and pos > neg else (-0.15 if excl and neg > pos else 0))
    compound = max(-1.0, min(1.0, raw * 3))
    norm = (abs(compound) * total) or 1
    return {
        "compound": round(compound, 4),
        "pos": round(min(1.0, (pos / norm) + (abs(compound) if compound > 0 else 0) * 0.5), 4),
        "neu": round(max(0.0, 1 - abs(compound)) , 4),
        "neg": round(min(1.0, (neg / norm) + (abs(compound) if compound < 0 else 0) * 0.5), 4),
    }


def _detect_intents(text: str) -> dict[str, int]:
    low = text.lower()
    found: dict[str, int] = {}
    for intent, patterns in INTENT_PATTERNS.items():
        count = sum(len(re.findall(p, low)) for p in patterns)
        if count:
            found[intent] = count
    return found


def analyze_text(text: str) -> dict:
    """One text -> sentiment + intents + indexes. Never raises."""
    text = (text or "").strip()
    out: dict = {"chars": len(text), "questions": len(_Q_RE.findall(text))}
    if not text:
        out.update({"compound": 0.0, "pos": 0.0, "neu": 1.0, "neg": 0.0,
                    "polarity": 0.0, "subjectivity": 0.0,
                    "intents": {}, "engine": "empty"})
        return out

    engine_bits = []
    if _VADER is not None:
        scores = _VADER.polarity_scores(text)
        out.update({"compound": scores.get("compound", 0.0), "pos": scores.get("pos", 0.0),
                    "neu": scores.get("neu", 0.0), "neg": scores.get("neg", 0.0)})
        engine_bits.append("vader")
    else:
        out.update(_lexicon_sentiment(text))
        engine_bits.append("fallback-lexicon")
    if TextBlob is not None:
        try:
            blob = TextBlob(text)
            out["polarity"] = round(float(blob.sentiment.polarity), 4)
            out["subjectivity"] = round(float(blob.sentiment.subjectivity), 4)
            engine_bits.append("textblob")
        except Exception:  # noqa: BLE001 — missing corpora etc.
            out.setdefault("polarity", 0.0)
            out.setdefault("subjectivity", 0.0)
    else:
        out["polarity"] = out["compound"]
        out["subjectivity"] = round(min(1.0, len(_Q_RE.findall(text)) * 0.25), 4)
    out["intents"] = _detect_intents(text)
    out["engine"] = "+".join(engine_bits)
    return out


def _ai_refine(text: str, intents: dict[str, int]) -> dict:
    """Optional local-model intent refinement. Returns {} when the model is
    down/unhelpful — the regex taxonomy already produced a usable answer."""
    try:
        from core.local_ai import chat_text, extract_json

        raw = chat_text(
            [{"role": "system", "content":
                "You are a sales-call psychologist. Classify the lead's PRIMARY intent "
                "(pricing|objection|buying_signal|competitor|urgency|trust_building|"
                'scheduling|information) and their likely personality style '
                '(analytical|driver|amiable|expressive). Reply ONLY as JSON: '
                '{"intent": "...", "style": "...", "note": "one sentence"}. No prose.'},
             {"role": "user", "content": text[:1500]}],
            temperature=0.2, max_tokens=120)
        data = extract_json(raw)
        if isinstance(data, dict) and data.get("intent"):
            known = set(INTENT_PATTERNS)
            if data.get("intent") in known and not intents:
                intents[data["intent"]] = 1
            return {"intent": data["intent"], "style": data.get("style", ""),
                    "note": str(data.get("note", ""))[:300]}
    except Exception as exc:  # noqa: BLE001
        log.info("psych AI refinement unavailable: %s", exc)
    return {}


# --------------------------------------------------------------------------------------
# lead-level profiling
# --------------------------------------------------------------------------------------

def _index_from(words: list[str], text: str, span: int) -> int:
    hits = sum(text.count(w) for w in words)
    return max(0, min(100, int(hits * span)))


def profile_lead(lead: CC_Lead, extra_text: str = "", *, with_ai: bool = True) -> CC_PsychMetrics:
    """Analyze every inbound message we have on the lead (+extra_text) and
    persist a fresh CC_PsychMetrics snapshot, then update the lead's
    psych_state / intent_score / stage. Returns the snapshot."""
    texts: list[str] = []
    for conv in lead.conversations.all():
        for msg in conv.messages.filter(direction="in").order_by("created_at"):
            if msg.body.strip():
                texts.append(msg.body)
    if extra_text.strip():
        texts.append(extra_text.strip())
    if not texts and lead.research_notes.strip():
        texts.append(lead.research_notes[:1500])

    agg = {"compound": [], "pos": [], "neu": [], "neg": [], "polarity": [],
           "subjectivity": [], "intents": {}, "engines": set()}
    for t in texts[:12]:  # recent window keeps the profile current, not archaeological
        a = analyze_text(t)
        for k in ("compound", "pos", "neu", "neg", "polarity", "subjectivity"):
            agg[k].append(float(a.get(k, 0.0)))
        agg["engines"].add(a.get("engine", ""))
        for intent, n in (a.get("intents") or {}).items():
            agg["intents"][intent] = agg["intents"].get(intent, 0) + n

    joined = " \n".join(texts).lower()
    ai_note = _ai_refine(texts[-1] if texts else "", dict(agg["intents"])) if with_ai else {}
    if ai_note.get("intent") and ai_note["intent"] not in agg["intents"]:
        agg["intents"][ai_note["intent"]] = 1

    primary_intent = max(agg["intents"], key=agg["intents"].get) if agg["intents"] else "information"

    def _avg(key: str) -> float:
        return round(sum(agg[key]) / len(agg[key]), 4) if agg[key] else 0.0

    metrics = CC_PsychMetrics.objects.create(
        lead=lead,
        texts_analyzed=len(texts),
        sentiment_compound=_avg("compound"),
        sentiment_pos=_avg("pos"),
        sentiment_neu=_avg("neu"),
        sentiment_neg=_avg("neg"),
        polarity=_avg("polarity"),
        subjectivity=_avg("subjectivity"),
        engine="+".join(sorted(agg["engines"]))[:32],
        intents=agg["intents"],
        primary_intent=primary_intent,
        urgency_index=_index_from(_URGENCY_WORDS, joined, 18),
        trust_index=max(20, min(100, 50 + int(_avg("compound") * 40)
                                 + _index_from(_TRUST_WORDS, joined, 8))),
        authority_index=max(10, min(100, 50 + _index_from(["vp", "director", "ceo", "founder",
                                                            "head of", "manager"], joined, 12))),
        price_sensitivity=max(0, min(100, 50 + _index_from(_PRICE_WORDS, joined, 10)
                                     - int(_avg("compound") * 20))),
        persuasion_plan={},
        notes=ai_note.get("note", ""),
    )
    plan = plan_persuasion(metrics)
    metrics.persuasion_plan = plan
    metrics.save(update_fields=["persuasion_plan", "updated_at"])

    lead.psych_state = {
        "primary_intent": primary_intent,
        "sentiment_compound": _avg("compound"),
        "urgency_index": metrics.urgency_index,
        "trust_index": metrics.trust_index,
        "style": ai_note.get("style", ""),
        "profiled_at": utcnow().isoformat(),
        "last_inbound": (texts[-1][:500] if texts else ""),
    }
    lead.intent_score = max(lead.intent_score, min(100, metrics.urgency_index
                                                   + (25 if primary_intent in ("buying_signal", "pricing") else 0)))
    if lead.stage in ("new", "researched", "qualified"):
        lead.stage = "profiled"
    lead.save(update_fields=["psych_state", "intent_score", "stage", "updated_at"])
    log.info("psych profile for lead %s: intent=%s engine=%s plan=%s",
             lead.id, primary_intent, metrics.engine, plan.get("primary"))
    return metrics
