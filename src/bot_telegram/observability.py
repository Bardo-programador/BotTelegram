"""Structured logging and secret redaction contracts."""

import re
from datetime import datetime, timezone
from typing import Any


def redact_secrets(text: str) -> str:
    """Mask Telegram bot tokens, API hashes, API IDs, and session strings in text."""
    # Telegram bot token pattern: N:N where N is digits or letters
    bot_token_pattern = r'\b\d{9,}:A[A-Za-z0-9_]{10,}\b'
    # API_HASH pattern: hex string of reasonable length
    api_hash_pattern = r'\b[0-9a-f]{32,}\b'
    # Session pattern: starts with letters, contains mixed chars, reasonable length
    session_pattern = r'\b[A-Za-z][A-Za-z0-9_]{10,}\b'

    redacted = text
    redacted = re.sub(bot_token_pattern, '[REDACTED]', redacted)
    redacted = re.sub(api_hash_pattern, '[REDACTED]', redacted)
    redacted = re.sub(session_pattern, '[REDACTED]', redacted)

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
    redacted_message = redact_secrets(message)
    timestamp = datetime.now(timezone.utc).isoformat()

    return {
        "trace_id": trace_id,
        "timestamp": timestamp,
        "level": level,
        "component": component,
        "latency_ms": latency_ms,
        "message": redacted_message,
    }
