"""Validation utilities. The pure logic lives in aether_shared.validation so
Django and the FastAPI engine cannot drift; this module re-exports it plus
Django-local password policy and avatar checks."""
from __future__ import annotations

import re
from pathlib import Path

from aether_shared.validation import (  # noqa: F401 — re-exports
    ValidationError,
    answer_visible,
    is_valid_email,
    is_valid_phone,
    validate_answers,
    validate_questions,
)

COMMON_PASSWORDS_PATH = Path(__file__).parent / "data" / "common_passwords.txt"

_wordlist_cache: set[str] | None = None


def load_common_passwords() -> set[str]:
    """The breach wordlist (backend/core/data/common_passwords.txt), cached on
    first use. A missing/unreadable file logs a warning and yields an empty
    set instead of crashing every password validation."""
    global _wordlist_cache
    if _wordlist_cache is None:
        try:
            _wordlist_cache = {
                line.strip().lower()
                for line in COMMON_PASSWORDS_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
                if line.strip()
            }
        except OSError as exc:
            import logging

            logging.getLogger("aether.validators").warning(
                "common password wordlist unavailable (%s) — breach-list check disabled", exc,
            )
            _wordlist_cache = set()
    return _wordlist_cache


def validate_password(password: str, *, email: str | None = None) -> None:
    """Strong-password policy: length, classes, local breach wordlist, patterns."""
    if len(password) < 10:
        raise ValidationError("Password must be at least 10 characters long.")
    if len(password) > 128:
        raise ValidationError("Password must be at most 128 characters long.")
    if not re.search(r"[A-Za-z]", password) or not re.search(r"[0-9]", password):
        raise ValidationError("Password must contain both letters and numbers.")
    lower = password.lower()
    if lower in load_common_passwords():
        raise ValidationError("This password appears in known breach lists. Please choose another.")
    if re.search(r"(.)\1{3,}", password):
        raise ValidationError("Password must not repeat the same character more than 3 times.")
    for seq in ("0123456789", "9876543210", "abcdefghijklmnopqrstuvwxyz"):
        for i in range(len(seq) - 3):
            frag = seq[i : i + 4]
            if frag in lower or frag[::-1] in lower:
                raise ValidationError("Password must not contain long sequential runs.")
    if email:
        local = email.split("@")[0].lower()
        if len(local) >= 4 and local in lower:
            raise ValidationError("Password must not contain your email address.")


class DjangoPasswordPolicyValidator:
    """AUTH_PASSWORD_VALIDATORS adapter around validate_password().

    Django's admin site, ``createsuperuser`` and ``changepassword`` only run
    validators registered in ``AUTH_PASSWORD_VALIDATORS`` — the raw function
    above covers the API endpoints but not those paths. This adapter enforces
    the identical policy (translated to django.core ValidationError) wherever
    Django itself validates a password."""

    def validate(self, password: str, user=None) -> None:  # noqa: D401 — Django validator protocol
        email = getattr(user, "email", None) if user is not None else None
        try:
            validate_password(password, email=email)
        except ValidationError as exc:
            from django.core.exceptions import ValidationError as DjangoValidationError

            raise DjangoValidationError(str(exc)) from exc

    def get_help_text(self) -> str:
        return (
            "Your password must be at least 10 characters long, contain letters and "
            "numbers, and must not be a well-known or breached password."
        )


IMAGE_MAGIC = {
    b"\x89PNG\r\n\x1a\n": "png",
    b"\xff\xd8\xff": "jpeg",
    b"RIFF": "webp",  # RIFF....WEBP verified below
}


def detect_image_type(head: bytes) -> str | None:
    for magic, ext in IMAGE_MAGIC.items():
        if head.startswith(magic):
            if ext == "webp" and head[8:12] != b"WEBP":
                return None
            return ext
    return None
