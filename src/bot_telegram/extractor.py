"""LLM-backed structured deal extraction contracts."""

import json
from typing import Protocol

from bot_telegram.models import ExtractedOffer, RawPromoMessage


class LLMClientProtocol(Protocol):
    """Protocol for an async LLM client returning JSON text."""

    async def complete_json(self, prompt: str) -> str:
        """Generate a JSON response for the given extraction prompt."""
        ...


class OfferExtractor:
    """Extracts and validates an ExtractedOffer from a RawPromoMessage."""

    def __init__(self, llm_client: LLMClientProtocol) -> None:
        self.llm_client = llm_client

    async def extract(self, message: RawPromoMessage) -> ExtractedOffer | None:
        """Extract an offer from the message, returning None on invalid output or failure."""
        try:
            prompt = f"Extract offer from message: {message.text}"
            raw_json = await self.llm_client.complete_json(prompt)
        except Exception:
            return None

        try:
            data = json.loads(raw_json)
        except (json.JSONDecodeError, ValueError):
            return None

        try:
            offer = ExtractedOffer(**data)
        except Exception:
            return None

        offer.source_chat_id = message.chat_id
        offer.source_message_id = message.message_id
        return offer
