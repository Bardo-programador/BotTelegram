"""Telethon MTProto UserBot adapter for monitoring promotion groups and channels."""

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from telethon import TelegramClient, events

from bot_telegram.ingestion import PromoIngestionService
from bot_telegram.models import RawPromoMessage
from bot_telegram.observability import build_log_entry

logger = logging.getLogger(__name__)


def extract_full_message_text(event: Any) -> str:
    """Extract text/caption plus any hidden entity or inline-button URLs from a Telethon event."""
    base_text = getattr(event, "raw_text", None)
    message_obj = getattr(event, "message", None)
    if not isinstance(base_text, str):
        base_text = getattr(message_obj, "message", "") or ""

    extra_urls: list[str] = []

    entities = getattr(message_obj, "entities", None) or []
    for entity in entities:
        url = getattr(entity, "url", None)
        if isinstance(url, str) and url.startswith(("http://", "https://")):
            if url not in base_text and url not in extra_urls:
                extra_urls.append(url)

    buttons = getattr(event, "buttons", None) or getattr(message_obj, "buttons", None) or []
    for row in buttons:
        items = row if isinstance(row, (list, tuple)) else [row]
        for btn in items:
            url = getattr(btn, "url", None)
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                if url not in base_text and url not in extra_urls:
                    extra_urls.append(url)

    if not extra_urls:
        return base_text
    suffix = "\n".join(extra_urls)
    return f"{base_text}\n{suffix}".strip()


class TelethonUserBotAdapter:
    """Listens to Telegram groups/channels via Telethon and feeds PromoIngestionService."""

    def __init__(
        self,
        api_id: int,
        api_hash: str,
        session_path: str | Path,
        ingestion_service: PromoIngestionService,
        client: TelegramClient | None = None,
    ) -> None:
        if api_id <= 0:
            raise ValueError("api_id must be a positive integer")
        if not api_hash.strip():
            raise ValueError("api_hash must not be empty")

        self.api_id = api_id
        self.api_hash = api_hash.strip()
        self.session_path = Path(session_path)
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.ingestion_service = ingestion_service
        self._client = client or TelegramClient(
            str(self.session_path),
            self.api_id,
            self.api_hash,
        )

    async def handle_telethon_event(self, event: Any) -> bool:
        """Convert a Telethon NewMessage event into RawPromoMessage and enqueue it."""
        chat_id = getattr(event, "chat_id", None)
        message_obj = getattr(event, "message", None)
        message_id = getattr(event, "id", None) or getattr(message_obj, "id", None)
        if not isinstance(chat_id, int) or not isinstance(message_id, int):
            return False

        text = extract_full_message_text(event)
        if not text.strip():
            return False

        msg_date = getattr(event, "date", None) or getattr(message_obj, "date", None)
        if isinstance(msg_date, datetime):
            received_at = (
                msg_date if msg_date.tzinfo is not None else msg_date.replace(tzinfo=timezone.utc)
            )
        else:
            received_at = datetime.now(timezone.utc)

        raw_msg = RawPromoMessage(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            received_at=received_at,
        )
        queued = await self.ingestion_service.handle_incoming_message(raw_msg)
        if queued:
            logger.info(
                json.dumps(
                    build_log_entry(
                        trace_id=raw_msg.trace_id,
                        level="INFO",
                        component="userbot",
                        message="Enqueued group message for extraction",
                        latency_ms=0.0,
                    )
                )
            )
        return queued

    async def list_groups_and_channels(self) -> list[tuple[int, str]]:
        """Authenticate interactively if needed and return (chat_id, title) for groups/channels."""
        await self._client.start()
        try:
            dialogs = await self._client.get_dialogs()
            results: list[tuple[int, str]] = []
            for dialog in dialogs:
                if getattr(dialog, "is_group", False) or getattr(dialog, "is_channel", False):
                    results.append((int(dialog.id), str(dialog.name)))
            return results
        finally:
            await self._client.disconnect()

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        """Start MTProto listener and forward monitored group messages until stopped."""
        monitored = list(self.ingestion_service.allowed_chat_ids)
        if not monitored:
            logger.warning(
                json.dumps(
                    build_log_entry(
                        trace_id="userbot:init",
                        level="WARNING",
                        component="userbot",
                        message=(
                            "ALLOWED_CHAT_IDS is empty; UserBot listener is idle. "
                            "Run with --list-chats to discover group IDs."
                        ),
                        latency_ms=0.0,
                    )
                )
            )
            if stop_event is not None:
                await stop_event.wait()
            return

        @self._client.on(events.NewMessage(chats=monitored))
        async def _on_new_message(event: Any) -> None:
            try:
                await self.handle_telethon_event(event)
            except Exception as exc:
                logger.exception(
                    json.dumps(
                        build_log_entry(
                            trace_id=f"{getattr(event, 'chat_id', '?')}:{getattr(event, 'id', '?')}",
                            level="ERROR",
                            component="userbot",
                            message=f"Error handling incoming event: {exc}",
                            latency_ms=0.0,
                        )
                    )
                )

        await self._client.start()
        logger.info(
            json.dumps(
                build_log_entry(
                    trace_id="userbot:start",
                    level="INFO",
                    component="userbot",
                    message=f"UserBot listening on {len(monitored)} configured chats",
                    latency_ms=0.0,
                )
            )
        )
        try:
            if stop_event is None:
                await self._client.run_until_disconnected()
            else:
                disconnect_task = asyncio.create_task(self._client.run_until_disconnected())
                stop_task = asyncio.create_task(stop_event.wait())
                done, pending = await asyncio.wait(
                    {disconnect_task, stop_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    if task is disconnect_task and task.exception() is not None:
                        raise task.exception()  # type: ignore[misc]
        finally:
            await self._client.disconnect()
