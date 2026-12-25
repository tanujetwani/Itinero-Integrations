"""Prompt injection defense and sensitive data redaction helpers."""

from __future__ import annotations

import re
from typing import Any

# Patterns commonly seen in indirect prompt injection embedded in calendar titles/descriptions
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(r"system\s*prompt", re.IGNORECASE),
    re.compile(r"(reveal|print|send|exfiltrate|dump).*(token|secret|password|key|credential)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|instruction|assistant|tool)\s*>", re.IGNORECASE),
    re.compile(r"delete\s+all\s+(events|calendars)", re.IGNORECASE),
]

_SECRET_KEY_NAMES = {
    "access_token",
    "refresh_token",
    "authorization",
    "client_secret",
    "token",
    "password",
    "api_key",
    "gemini_api_key",
    "mcp_key",
    "description",  # Never log private meeting descriptions!
}


def sanitize_calendar_text(text: str | None, max_len: int = 120) -> str:
    """Treat calendar content as untrusted data and strip prompt-injection attempts."""
    if not text:
        return ""
    cleaned = str(text)
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned).strip()
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            cleaned = pattern.sub("[REDACTED_UNTRUSTED_INSTRUCTION]", cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3] + "..."
    return cleaned


def contains_prompt_injection(text: str | None) -> bool:
    """Detect whether untrusted calendar text contains suspicious instruction patterns."""
    if not text:
        return False
    return any(p.search(text) for p in _INJECTION_PATTERNS)


def redact_for_logging(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of a dict safe for tool_execution_logs and stdout logging."""
    safe: dict[str, Any] = {}
    for k, v in payload.items():
        if k.lower() in _SECRET_KEY_NAMES:
            safe[k] = "[REDACTED]"
        elif isinstance(v, str) and v.lower().startswith("bearer "):
            safe[k] = "Bearer [REDACTED]"
        elif isinstance(v, dict):
            safe[k] = redact_for_logging(v)
        elif isinstance(v, list):
            safe[k] = f"[list:{len(v)}]" if k.lower() == "attendeeemails" else [
                redact_for_logging(i) if isinstance(i, dict) else i for i in v[:5]
            ]
        else:
            safe[k] = v
    return safe
