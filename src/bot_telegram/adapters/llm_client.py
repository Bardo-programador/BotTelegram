"""Async Ollama adapters implementing LLMClientProtocol and EmbeddingClientProtocol."""

from typing import Any

import httpx

from bot_telegram.models import ExtractedOffer

_EXTRACTION_SYSTEM_PROMPT = (
    "You extract structured e-commerce promotion offers from Portuguese Telegram messages. "
    "Return ONLY valid JSON matching the requested schema. "
    "Use dot-decimal numbers for prices preserving cents (e.g. 'R$ 363.84' -> 363.84, 'R$ 4299.90' -> 4299.90; NEVER multiply by 100). "
    "For '10x de R$ 479.90', set installments_count=10 and price_installment=4799.00 (total installment price). "
    "Use null for missing optional fields (price_installment, installments_count, coupon, store)."
)


class OllamaClientBase:
    """Shared async HTTP transport for Ollama /api/chat JSON-schema calls."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "granite4.1:3b",
        timeout_seconds: float = 30.0,
        num_ctx: int = 4096,
        keep_alive: str = "10m",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.num_ctx = num_ctx
        self.keep_alive = keep_alive
        self._external_client = http_client

    async def _post_chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "think": False,
            "format": json_schema,
            "keep_alive": self.keep_alive,
            "options": {
                "temperature": 0.1,
                "num_ctx": self.num_ctx,
            },
        }
        url = f"{self.base_url}/api/chat"

        if self._external_client is not None:
            response = await self._external_client.post(
                url,
                json=payload,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                data = response.json()

        content = data.get("message", {}).get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Ollama response missing message.content")
        return content


class OllamaLLMClient(OllamaClientBase):
    """Implements LLMClientProtocol using Ollama structured JSON outputs."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        schema = ExtractedOffer.model_json_schema()
        properties = dict(schema.get("properties", {}))
        properties.pop("source_chat_id", None)
        properties.pop("source_message_id", None)
        schema["properties"] = properties
        self._schema = schema

    async def complete_json(self, prompt: str) -> str:
        """Send an offer extraction prompt to Ollama and return raw JSON text."""
        return await self._post_chat_json(
            system_prompt=_EXTRACTION_SYSTEM_PROMPT,
            user_prompt=prompt,
            json_schema=self._schema,
        )


class OllamaEmbeddingClient:
    """Implements EmbeddingClientProtocol using Ollama /api/embed."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "bge-m3",
        timeout_seconds: float = 15.0,
        keep_alive: str = "10m",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.keep_alive = keep_alive
        self._external_client = http_client

    async def embed_text(self, text: str) -> list[float]:
        """Compute a dense embedding vector for text via Ollama /api/embed."""
        cleaned = text.strip()
        if not cleaned:
            return []

        url = f"{self.base_url}/api/embed"
        payload: dict[str, Any] = {
            "model": self.model,
            "input": cleaned,
            "keep_alive": self.keep_alive,
        }

        if self._external_client is not None:
            response = await self._external_client.post(
                url,
                json=payload,
                timeout=self.timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
                data = response.json()

        embeddings = data.get("embeddings")
        if isinstance(embeddings, list) and embeddings and isinstance(embeddings[0], list):
            return [float(x) for x in embeddings[0]]

        single = data.get("embedding")
        if isinstance(single, list) and single:
            return [float(x) for x in single]

        raise ValueError("Ollama /api/embed response missing embeddings vector")
