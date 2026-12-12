"""Asynchronous UserBot message ingestion contract."""

import asyncio

from bot_telegram.models import RawPromoMessage


class PromoIngestionService:
    """Filters incoming group messages and pushes them onto an async queue."""

    def __init__(
        self,
        allowed_chat_ids: set[int],
        queue: asyncio.Queue[RawPromoMessage],
    ) -> None:
        self.allowed_chat_ids = allowed_chat_ids
        self.queue = queue

    async def handle_incoming_message(self, message: RawPromoMessage) -> bool:
        """Enqueue the message if its chat_id is monitored; return True when queued."""
        if message.chat_id not in self.allowed_chat_ids:
            return False
        await self.queue.put(message)
        return True
