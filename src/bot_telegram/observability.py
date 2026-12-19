"""Structured logging and secret redaction contracts."""

import re
from datetime import datetime, timezone
from typing import Any

_BOT_TOKEN_RE = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{20,}\b")
_SENSITIVE_KV_RE = re.compile(
    r"\b(BOT_TOKEN|API_HASH|API_ID|SESSION|SESSION_STRING|API_KEY)\s*=\s*([^\s,;]+)",
    re.IGNORECASE,
)
_HEX_SECRET_RE = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def redact_secrets(text: str) -> str:
    """Mask Telegram bot tokens, API hashes, API IDs, and session strings in text."""
    redacted = _SENSITIVE_KV_RE.sub(r"\1=[REDACTED]", text)
    redacted = _BOT_TOKEN_RE.sub("[REDACTED]", redacted)
    redacted = _HEX_SECRET_RE.sub("[REDACTED]", redacted)
    return redacted


def build_log_entry(
    *,
    trace_id: str,
    level: str,
    component: str,
    message: str,
    latency_ms: float,
) -> dict[str, Any]:
    """Build a structured log dictionary with redacted message and UTC timestamp."""
    return {
        "trace_id": trace_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "level": level,
        "component": component,
        "latency_ms": latency_ms,
        "message": redact_secrets(message),
    }
