"""Official Telegram Bot HTTP adapter for private chat polling and notifications."""

import asyncio
import json
import logging
from typing import Any

import httpx

from bot_telegram.alerts import FloodWaitError
from bot_telegram.bot import PromoBotService
from bot_telegram.observability import build_log_entry

logger = logging.getLogger(__name__)


class TelegramBotAdapter:
    """Implements TelegramNotifierProtocol and polls private-chat updates via Bot API."""

    def __init__(
        self,
        bot_token: str,
        bot_service: PromoBotService | None = None,
        allowed_user_ids: set[int] | None = None,
        poll_timeout: int = 25,
        base_url: str = "https://api.telegram.org",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not bot_token.strip():
            raise ValueError("bot_token must not be empty")
        self._bot_token = bot_token.strip()
        self.bot_service = bot_service
        self.allowed_user_ids = allowed_user_ids if allowed_user_ids is not None else set()
        self.poll_timeout = poll_timeout
        self.base_url = base_url.rstrip("/")
        self._external_client = http_client

    def _method_url(self, method: str) -> str:
        return f"{self.base_url}/bot{self._bot_token}/{method}"

    async def _post(
        self,
        method: str,
        payload: dict[str, Any],
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        url = self._method_url(method)
        if self._external_client is not None:
            response = await self._external_client.post(url, json=payload, timeout=timeout)
        else:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload)

        if response.status_code == 429:
            retry_after = 1.0
            try:
                body = response.json()
                retry_after = float(
                    body.get("parameters", {}).get("retry_after", 1.0)
                )
            except (ValueError, TypeError):
                pass
            raise FloodWaitError(retry_after=retry_after)

        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not data.get("ok", False):
            raise RuntimeError(f"Telegram Bot API {method} returned non-ok payload")
        return data

    async def send_message(self, user_id: int, text: str) -> None:
        """Deliver a private message to user_id, raising FloodWaitError on HTTP 429."""
        await self._post(
            "sendMessage",
            {
                "chat_id": user_id,
                "text": text,
                "disable_web_page_preview": True,
            },
            timeout=15.0,
        )

    async def _send_with_flood_retry(self, user_id: int, text: str) -> None:
        try:
            await self.send_message(user_id=user_id, text=text)
        except FloodWaitError as exc:
            await asyncio.sleep(exc.retry_after)
            await self.send_message(user_id=user_id, text=text)

    async def handle_update(self, update: dict[str, Any]) -> None:
        """Authorize and process a single Telegram Update dictionary."""
        message = update.get("message")
        if not isinstance(message, dict):
            return

        chat = message.get("chat", {})
        if chat.get("type") != "private":
            return

        sender = message.get("from", {})
        user_id = sender.get("id")
        text = message.get("text")
        if not isinstance(user_id, int) or not isinstance(text, str):
            return

        first_token = text.strip().split()[0].split("@", 1)[0].lower() if text.strip() else ""
        if first_token == "/id":
            await self._send_with_flood_retry(
                user_id=user_id,
                text=f"Seu user_id no Telegram é: {user_id}",
            )
            return

        if not self.allowed_user_ids:
            await self._send_with_flood_retry(
                user_id=user_id,
                text=(
                    f"🔒 Configure ALLOWED_USER_IDS={user_id} no seu arquivo .env "
                    "e reinicie o bot para liberar consultas e alertas."
                ),
            )
            return

        if user_id not in self.allowed_user_ids:
            logger.warning(
                json.dumps(
                    build_log_entry(
                        trace_id=f"bot:{user_id}",
                        level="WARNING",
                        component="telegram_bot",
                        message=f"Rejected unauthorized private message from user_id={user_id}",
                        latency_ms=0.0,
                    )
                )
            )
            await self._send_with_flood_retry(
                user_id=user_id,
                text="Acesso não autorizado.",
            )
            return

        if self.bot_service is None:
            return

        reply = await self.bot_service.handle_incoming_text(user_id=user_id, text=text)
        await self._send_with_flood_retry(user_id=user_id, text=reply)

    async def poll_once(self, offset: int | None = None) -> int | None:
        """Fetch one batch of updates via getUpdates, process them, and return next offset."""
        payload: dict[str, Any] = {
            "timeout": self.poll_timeout,
            "allowed_updates": ["message"],
        }
        if offset is not None:
            payload["offset"] = offset

        data = await self._post(
            "getUpdates",
            payload,
            timeout=float(self.poll_timeout) + 10.0,
        )
        updates = data.get("result", [])
        next_offset = offset
        if isinstance(updates, list):
            for item in updates:
                if not isinstance(item, dict):
                    continue
                update_id = item.get("update_id")
                if isinstance(update_id, int):
                    next_offset = update_id + 1
                try:
                    await self.handle_update(item)
                except Exception as exc:
                    logger.exception(
                        json.dumps(
                            build_log_entry(
                                trace_id=f"update:{update_id}",
                                level="ERROR",
                                component="telegram_bot",
                                message=f"Failed handling update: {exc}",
                                latency_ms=0.0,
                            )
                        )
                    )
        return next_offset

    async def run_polling(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously long-poll Telegram getUpdates until stop_event is set."""
        offset: int | None = None
        while stop_event is None or not stop_event.is_set():
            try:
                offset = await self.poll_once(offset=offset)
            except FloodWaitError as exc:
                await asyncio.sleep(exc.retry_after)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    json.dumps(
                        build_log_entry(
                            trace_id="bot:polling",
                            level="WARNING",
                            component="telegram_bot",
                            message=f"Polling error, retrying shortly: {exc}",
                            latency_ms=0.0,
                        )
                    )
                )
                await asyncio.sleep(2.0)
