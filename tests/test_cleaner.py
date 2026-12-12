"""Unit tests for message cleaning and noise filtering."""

import pytest

from bot_telegram.cleaner import clean_message_text, is_candidate_promo


def test_clean_message_text_preserves_prices_coupons_and_urls() -> None:
    """Collapse noisy spacing/invisible chars while keeping deal data intact."""
    dirty_text = (
        "🔥  Notebook\u200b   Gamer   Acer\n\n\n"
        "R$ 4.299,00   no   Pix\t\tCupom: GAMER200\n"
        "https://example.com/ofertas/nitro-v15   "
    )

    cleaned = clean_message_text(dirty_text)

    assert "R$ 4.299,00" in cleaned
    assert "GAMER200" in cleaned
    assert "https://example.com/ofertas/nitro-v15" in cleaned
    assert "\u200b" not in cleaned
    assert "   " not in cleaned


def test_is_candidate_promo_accepts_valid_deal_texts() -> None:
    """Accept messages containing realistic price and link signals."""
    sample = (
        "Monitor LG UltraGear 24 Full HD 144Hz\n"
        "R$ 799,00 com cupom MONITOR50\n"
        "https://example.com/ofertas/ultragear"
    )

    assert is_candidate_promo(sample) is True


@pytest.mark.parametrize("noise_text", ["", "   \n\t  ", "🔥🔥🔥", "😂😂😂"])
def test_is_candidate_promo_rejects_empty_and_emoji_only(noise_text: str) -> None:
    """Reject empty, whitespace-only, or emoji-only messages."""
    assert is_candidate_promo(noise_text) is False


def test_is_candidate_promo_rejects_casual_chat_without_offer_signals(
    noise_messages: list[str],
) -> None:
    """Reject conversational group messages lacking price/promo/URL signals."""
    for text in noise_messages:
        assert is_candidate_promo(text) is False
