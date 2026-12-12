"""Message cleaning and noise-filtering contracts."""

import re
from typing import Pattern


def clean_message_text(text: str) -> str:
    """Normalize noisy whitespace and invisible chars while keeping prices, coupons, and URLs."""
    # Collapse any sequence of whitespace (spaces, tabs, newlines, zero-width spaces, etc.)
    # into a single space, then strip leading/trailing whitespace.
    cleaned = re.sub(r"\s+", " ", text)
    return cleaned.strip()


def is_candidate_promo(text: str) -> bool:
    """Return True if the message appears to contain promotion/offer signals."""
    if not text or not text.strip():
        return False

    # Reject pure-emoji / pure-whitespace messages
    if re.fullmatch(r"\s*[\U0001F300-\U0001F9FF]+", text, flags=re.UNICODE):
        return False

    # Look for price-like patterns: R$ 1.299,00 or R$ 1299,00
    price_pattern: Pattern[str] = re.compile(
        r"\$?\s*[\d,]+\s*(?:,\d{2})?\s*(?:com\s+)?(?:no\s+)?(?:à\s+)?(?:ou\s+)?(?:de\s+)?\d+\s*x\s*\d+",
        re.IGNORECASE,
    )
    if not price_pattern.search(text):
        # Simpler fallback: any "R$" followed by digits and optional comma
        if not re.search(r"\$?\s*\d[\d,]*\s*(?:,\d{2})?\s*(?:no\s+)?(?:à\s+)?(?:ou\s+)?(?:de\s+)?\d+\s*x\s*\d+", text, re.IGNORECASE):
            # Even simpler: look for "R$" followed by digits
            if not re.search(r"\$?\s*\d[\d,]*", text):
                # Check for common coupon patterns
                if not re.search(r"Cupom:\s*\w+", text, re.IGNORECASE):
                    # Check for URL
                    if not re.search(r"https?://\S+", text):
                        return False

    return True
