"""Event-type question schema + attendee answer validation — pure functions
shared by Django (API) and FastAPI (engine) so validation cannot drift."""
from __future__ import annotations

import math
import re
from datetime import date

from aether_shared.enums import QUESTION_TYPES

_email_re = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_phone_re = re.compile(r"^\+?[0-9 \-().]{5,20}$")

MAX_TEXT_LENGTH = 2000        # string answers are capped at 2000 chars
MAX_NUMBER_MAGNITUDE = 1e12   # numeric answers bounded to |x| <= 1e12
_NON_FINITE_TOKENS = {"nan", "inf", "-inf", "+inf", "infinity", "-infinity", "+infinity"}


class ValidationError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def is_valid_email(value: str) -> bool:
    return bool(_email_re.match(value or ""))


def is_valid_phone(value: str) -> bool:
    return bool(_phone_re.match(value or ""))


def validate_questions(questions: list[dict]) -> list[dict]:
    """Schema-validate the document-shaped question list (JSONB). Conditional
    questions may only reference earlier questions (no cycles by construction)."""
    seen_ids: set[str] = set()
    for q in questions or []:
        if not isinstance(q, dict):
            raise ValidationError("Each question must be an object.")
        qid = str(q.get("id") or "").strip()
        label = str(q.get("label") or "").strip()
        qtype = str(q.get("type") or "").strip()
        if not re.match(r"^[a-z0-9_]{1,60}$", qid):
            raise ValidationError("Question ids must be snake_case slugs (max 60 chars).")
        if qid in seen_ids:
            raise ValidationError(f"Duplicate question id: {qid}")
        seen_ids.add(qid)
        if not label:
            raise ValidationError(f"Question {qid} needs a label.")
        if qtype not in QUESTION_TYPES:
            raise ValidationError(f"Question {qid} has invalid type {qtype!r}.")
        if qtype in ("single_select", "multi_select"):
            options = q.get("options") or []
            if not isinstance(options, list) or len(options) < 2:
                raise ValidationError(f"Question {qid} needs at least 2 options.")
        cond_on = q.get("conditional_on")
        if cond_on:
            if cond_on == qid:
                raise ValidationError(f"Question {qid} cannot depend on itself.")
            if cond_on not in seen_ids:
                raise ValidationError(
                    f"Question {qid} depends on {cond_on!r} which must appear BEFORE it (no cycles)."
                )
            if not q.get("conditional_values"):
                raise ValidationError(f"Conditional question {qid} needs conditional_values.")
    return questions or []


def answer_visible(q: dict, answers: dict) -> bool:
    cond_on = q.get("conditional_on")
    if not cond_on:
        return True
    given = answers.get(cond_on)
    vals = q.get("conditional_values") or []
    if isinstance(given, list):
        return bool(set(map(str, given)) & set(map(str, vals)))
    return str(given) in map(str, vals) if given is not None else False


def _is_missing(raw) -> bool:
    """Emptiness test that never mistakes real values for missing ones.

    0, 0.0 and False are legitimate answers; only None, "" and empty
    list/dict containers count as unanswered."""
    if raw is None or raw == "":
        return True
    return isinstance(raw, (list, dict)) and len(raw) == 0


def validate_answers(questions: list[dict], answers: dict) -> dict:
    """Validate attendee answers against the question schema (conditionals aware).
    Returns normalized answers; raises ValidationError on violations."""
    questions = questions or []
    normalized: dict = {}
    for q in questions:
        qid, qtype = q["id"], q["type"]
        raw = answers.get(qid)
        visible = answer_visible(q, answers)
        required = bool(q.get("required")) and visible
        if qtype == "checkbox" and (raw is None or raw == "" or raw == []):
            raw = False
        if _is_missing(raw):
            if required:
                raise ValidationError(f"Please answer: {q['label']}")
            continue
        if not visible:
            continue  # hidden conditional answers are ignored
        if qtype in ("short_text", "long_text"):
            if not isinstance(raw, str):
                raise ValidationError(f"{q['label']} must be text.")
            normalized[qid] = raw[:MAX_TEXT_LENGTH]
        elif qtype == "number":
            if isinstance(raw, str):
                if raw.strip().lower() in _NON_FINITE_TOKENS:
                    raise ValidationError(f"{q['label']} must be a finite number.")
                try:
                    num = float(raw)
                except (TypeError, ValueError):
                    raise ValidationError(f"{q['label']} must be a number.")
            elif isinstance(raw, bool) or not isinstance(raw, (int, float)):
                raise ValidationError(f"{q['label']} must be a number.")
            else:
                num = float(raw)
            if math.isnan(num) or math.isinf(num):
                raise ValidationError(f"{q['label']} must be a finite number.")
            if abs(num) > MAX_NUMBER_MAGNITUDE:
                raise ValidationError(f"{q['label']} is out of allowed range.")
            normalized[qid] = num
        elif qtype == "date":
            try:
                if isinstance(raw, str):
                    date.fromisoformat(raw[:10])
                normalized[qid] = raw
            except ValueError:
                raise ValidationError(f"{q['label']} must be a date (YYYY-MM-DD).")
        elif qtype == "email":
            if not is_valid_email(str(raw)):
                raise ValidationError(f"{q['label']} must be a valid email.")
            normalized[qid] = str(raw)
        elif qtype == "phone":
            if not is_valid_phone(str(raw)):
                raise ValidationError(f"{q['label']} must be a valid phone number.")
            normalized[qid] = str(raw)
        elif qtype in ("checkbox", "consent"):
            normalized[qid] = bool(raw)
            if qtype == "consent" and q.get("required") and not normalized[qid]:
                raise ValidationError(f"{q['label']} is required.")
        elif qtype == "single_select":
            if str(raw) not in [str(o) for o in q.get("options", [])]:
                raise ValidationError(f"{q['label']} must be one of the listed options.")
            normalized[qid] = str(raw)
        elif qtype == "multi_select":
            if not isinstance(raw, list) or not raw:
                raise ValidationError(f"{q['label']} must be a non-empty selection.")
            allowed = [str(o) for o in q.get("options", [])]
            if not all(str(v) in allowed for v in raw):
                raise ValidationError(f"{q['label']} contains invalid options.")
            normalized[qid] = [str(v) for v in raw]
    return normalized
