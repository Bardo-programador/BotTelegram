"""Async tests for LLM-based structured deal extraction."""

import json

from bot_telegram.extractor import OfferExtractor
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
