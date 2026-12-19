"""Async tests for LLM-based structured deal extraction."""

import json
from datetime import UTC, datetime
from decimal import Decimal

from bot_telegram.extractor import OfferExtractor, normalize_brl_prices_for_llm
from bot_telegram.models import ExtractedOffer, RawPromoMessage
from tests.conftest import FakeLLMClient


async def test_extractor_parses_clean_json_and_attaches_source_ids(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Extract an ExtractedOffer from clean JSON and attach message origin metadata."""
    payload = json.dumps(
        {
            "product": "Notebook Gamer Acer Nitro V15 RTX 3050",
            "price_cash": "4299.00",
            "price_installment": "4799.00",
            "installments_count": 10,
            "coupon": "GAMER200",
            "store": "Kabum",
            "url": "https://example.com/ofertas/nitro-v15",
        }
    )
    extractor = OfferExtractor(llm_client=FakeLLMClient(payload))

    offer = await extractor.extract(promo_notebook_msg)

    assert isinstance(offer, ExtractedOffer)
    assert offer.product == "Notebook Gamer Acer Nitro V15 RTX 3050"
    assert offer.coupon == "GAMER200"
    assert offer.source_chat_id == promo_notebook_msg.chat_id
    assert offer.source_message_id == promo_notebook_msg.message_id


async def test_extractor_strips_markdown_json_code_fences(
    promo_gpu_msg: RawPromoMessage,
) -> None:
    """Handle LLM output wrapped inside ```json ... ``` fences."""
    fenced_payload = (
        "```json\n"
        + json.dumps(
            {
                "product": "Radeon RX 6600 8GB",
                "price_cash": "1299.90",
                "coupon": "GPU100",
                "store": "Pichau",
                "url": "https://example.com/ofertas/rx-6600",
            }
        )
        + "\n```"
    )
    extractor = OfferExtractor(llm_client=FakeLLMClient(fenced_payload))

    offer = await extractor.extract(promo_gpu_msg)

    assert offer is not None
    assert offer.product == "Radeon RX 6600 8GB"
    assert offer.store == "Pichau"


async def test_extractor_returns_none_on_malformed_json(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Return None without raising when LLM returns non-JSON text."""
    extractor = OfferExtractor(llm_client=FakeLLMClient("{not valid json"))

    offer = await extractor.extract(promo_notebook_msg)

    assert offer is None


async def test_extractor_returns_none_on_invalid_schema_values(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Return None when JSON violates ExtractedOffer schema constraints."""
    invalid_payload = json.dumps(
        {
            "product": "Notebook Gamer",
            "price_cash": "-150.00",
            "url": "not-a-valid-url",
        }
    )
    extractor = OfferExtractor(llm_client=FakeLLMClient(invalid_payload))

    offer = await extractor.extract(promo_notebook_msg)

    assert offer is None


async def test_extractor_returns_none_when_llm_raises_error(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Return None gracefully when the LLM client times out or fails."""
    extractor = OfferExtractor(llm_client=FakeLLMClient(TimeoutError("LLM timeout")))

    offer = await extractor.extract(promo_notebook_msg)

    assert offer is None


def test_normalize_brl_prices_for_llm_converts_brazilian_formats() -> None:
    """Convert 'R$ 363,84' and 'R$ 4.299,90' into dot-decimal before prompting the LLM."""
    raw = "Fone Q30 💰 R$ 363,84 no pix ou R$ 4.299,90 e R$ 3.035"
    normalized = normalize_brl_prices_for_llm(raw)
    assert "R$ 363.84" in normalized
    assert "R$ 4299.90" in normalized
    assert "R$ 3035.00" in normalized


async def test_extractor_reconciles_100x_comma_stripped_price() -> None:
    """Repair 100x price errors (e.g. 36384.0 instead of 363.84) against message BRL amounts."""
    msg = RawPromoMessage(
        chat_id=-1003798721029,
        message_id=180441,
        text="Fone de Ouvido soundcore Q30 Anker 💰 R$ 363,84 no pix https://amzn.to/3TJPYYu",
        received_at=datetime(2026, 12, 15, 21, 0, 0, tzinfo=UTC),
    )
    bad_100x_payload = json.dumps(
        {
            "product": "Fone de Ouvido soundcore Q30 Anker",
            "price_cash": "36384.0",
            "url": "https://amzn.to/3TJPYYu",
        }
    )
    extractor = OfferExtractor(llm_client=FakeLLMClient(bad_100x_payload))

    offer = await extractor.extract(msg)

    assert offer is not None
    assert offer.price_cash == Decimal("363.84")

