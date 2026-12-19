"""Unit tests for the async Ollama LLM adapter."""

import json
from decimal import Decimal

import httpx
import pytest

from bot_telegram.adapters.llm_client import OllamaLLMClient
from bot_telegram.extractor import OfferExtractor
from bot_telegram.models import RawPromoMessage


async def test_ollama_llm_client_sends_schema_and_extracts_offer(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Send Ollama /api/chat request with ExtractedOffer JSON schema and parse response."""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "product": "Notebook Gamer Acer Nitro V15 RTX 3050",
                            "price_cash": "4299.00",
                            "price_installment": "4799.00",
                            "installments_count": 10,
                            "coupon": "GAMER200",
                            "store": "Kabum",
                            "url": "https://example.com/ofertas/nitro-v15",
                        }
                    ),
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OllamaLLMClient(
            base_url="http://192.168.0.104:11434",
            model="granite4.1:3b",
            http_client=http_client,
        )
        extractor = OfferExtractor(llm_client=client)
        offer = await extractor.extract(promo_notebook_msg)

    assert captured["url"] == "http://192.168.0.104:11434/api/chat"
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["model"] == "granite4.1:3b"
    assert body["stream"] is False
    assert body["think"] is False
    assert "properties" in body["format"]
    assert offer is not None
    assert offer.product == "Notebook Gamer Acer Nitro V15 RTX 3050"
    assert offer.price_cash == Decimal("4299.00")
    assert offer.source_chat_id == promo_notebook_msg.chat_id


async def test_ollama_llm_client_raises_on_http_error() -> None:
    """Propagate HTTP error so OfferExtractor handles it gracefully as None."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "model loading"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OllamaLLMClient(http_client=http_client)
        with pytest.raises(httpx.HTTPStatusError):
            await client.complete_json("Extract offer")
