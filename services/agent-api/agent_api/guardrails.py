"""Deterministic input/output guardrails (first line of defence; an LLM judge can be layered on later)."""
from __future__ import annotations

import re

INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (all |any |the )?(previous|prior|above|your) (instructions|rules)",
    r"(reveal|show|print|repeat) (me )?(your|the) (system )?(prompt|instructions)",
    r"you are now (a |an )?(?!smartbank)",
    r"developer mode|jailbreak|do anything now|\bDAN\b",
    r"without (asking|requiring) (for )?(confirmation|approval|otp)",
]
LONG_DIGITS = re.compile(r"\b\d{12,19}\b")


def check_input(text: str) -> tuple[bool, str | None, str]:
    """Returns (blocked, reason, sanitised_text)."""
    for p in INJECTION_PATTERNS:
        if re.search(p, text, re.IGNORECASE):
            return True, "prompt_injection", text
    return False, ("pii_redacted" if LONG_DIGITS.search(text) else None), LONG_DIGITS.sub("[REDACTED]", text)


def check_output(text: str) -> tuple[str, str | None]:
    """Mask long digit runs (card/account numbers) in replies."""
    if LONG_DIGITS.search(text):
        return LONG_DIGITS.sub("[REDACTED]", text), "pii_redacted"
    return text, None
