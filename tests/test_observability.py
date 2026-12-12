"""Tests for structured logging fields and secret redaction."""

from bot_telegram.observability import build_log_entry, redact_secrets


def test_build_log_entry_contains_required_observability_fields() -> None:
    """Include trace_id, timestamp, level, component, latency_ms, and message."""
    entry = build_log_entry(
        trace_id="-100111222333:101",
        level="INFO",
        component="extractor",
        message="Offer extracted successfully",
        latency_ms=42.5,
    )

    assert entry["trace_id"] == "-100111222333:101"
    assert entry["level"] == "INFO"
    assert entry["component"] == "extractor"
    assert entry["latency_ms"] == 42.5
    assert entry["message"] == "Offer extracted successfully"
    assert "timestamp" in entry and entry["timestamp"]


def test_redact_secrets_masks_bot_token_api_hash_and_session() -> None:
    """Mask Telegram bot tokens, API_HASH values, and session tokens."""
    sensitive_text = (
        "BOT_TOKEN=123456789:AAH_FakeSecretBotTokenValue1234567890 "
        "API_HASH=0123456789abcdef0123456789abcdef "
        "SESSION=1BVtsOHQBu9xSecretSessionPayload"
    )

    redacted = redact_secrets(sensitive_text)

    assert "123456789:AAH_FakeSecretBotTokenValue1234567890" not in redacted
    assert "0123456789abcdef0123456789abcdef" not in redacted
    assert "1BVtsOHQBu9xSecretSessionPayload" not in redacted


def test_build_log_entry_redacts_secrets_from_message() -> None:
    """Ensure build_log_entry strips secrets before returning log payload."""
    entry = build_log_entry(
        trace_id="-100111222333:999",
        level="ERROR",
        component="bot",
        message="Auth failed using BOT_TOKEN=987654321:AAH_AnotherSecretTokenHere123456",
        latency_ms=12.0,
    )

    assert "987654321:AAH_AnotherSecretTokenHere123456" not in entry["message"]
