"""Async tests for UserBot group message ingestion into asyncio.Queue."""

import asyncio

from bot_telegram.ingestion import PromoIngestionService
from bot_telegram.models import RawPromoMessage


async def test_ingestion_enqueues_message_from_monitored_group(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Enqueue messages belonging to configured promo groups and return True."""
    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue()
    service = PromoIngestionService(
        allowed_chat_ids={promo_notebook_msg.chat_id},
        queue=queue,
    )

    queued = await service.handle_incoming_message(promo_notebook_msg)

    assert queued is True
    assert queue.qsize() == 1


async def test_ingestion_ignores_unconfigured_chat(
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Ignore messages from chats outside allowed_chat_ids and return False."""
    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue()
    service = PromoIngestionService(
        allowed_chat_ids={-100999999999},
        queue=queue,
    )

    queued = await service.handle_incoming_message(promo_notebook_msg)

    assert queued is False
    assert queue.empty() is True


async def test_ingestion_preserves_payload_and_trace_id(
    promo_gpu_msg: RawPromoMessage,
) -> None:
    """Preserve the complete RawPromoMessage and its trace_id through the queue."""
    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue()
    service = PromoIngestionService(
        allowed_chat_ids={promo_gpu_msg.chat_id},
        queue=queue,
    )

    await service.handle_incoming_message(promo_gpu_msg)
    item = await queue.get()

    assert item == promo_gpu_msg
    assert item.trace_id == promo_gpu_msg.trace_id
