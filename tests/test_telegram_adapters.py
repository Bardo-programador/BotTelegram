"""Unit and integration tests for Official Bot routing, TelegramBotAdapter, and UserBotAdapter."""

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from bot_telegram.adapters.telegram_bot import TelegramBotAdapter
from bot_telegram.adapters.telegram_userbot import (
    TelethonUserBotAdapter,
    extract_full_message_text,
)
from bot_telegram.alerts import FloodWaitError
from bot_telegram.bot import PromoBotService
from bot_telegram.ingestion import PromoIngestionService
from bot_telegram.models import ExtractedOffer, OfferSearchQuery, RawPromoMessage
from tests.conftest import (
    FakeAlertRepository,
    FakeOfferRepository,
    FakeQueryIntentParser,
)


async def test_bot_service_routes_slash_commands_and_brl_prices() -> None:
    """Route /alerta (BRL format), /alertas, /remover, /id, and free-text search."""
    offer_repo = FakeOfferRepository()
    alert_repo = FakeAlertRepository()
    parser = FakeQueryIntentParser(OfferSearchQuery(product_keyword="SSD"))
    bot = PromoBotService(
        offer_repo=offer_repo,  # type: ignore[arg-type]
        alert_repo=alert_repo,  # type: ignore[arg-type]
        intent_parser=parser,
    )

    id_reply = await bot.handle_incoming_text(user_id=777, text="/id")
    assert "777" in id_reply

    create_reply = await bot.handle_incoming_text(
        user_id=777,
        text="/alerta nitro v15 4.299,90",
    )
    assert "nitro v15" in create_reply
    created_alerts = alert_repo.list_user_alerts(777)
    assert len(created_alerts) == 1
    assert created_alerts[0].target_price == Decimal("4299.90")

    list_reply = await bot.handle_incoming_text(user_id=777, text="/alertas")
    assert f"#{created_alerts[0].id}" in list_reply

    remove_reply = await bot.handle_incoming_text(
        user_id=777,
        text=f"/remover #{created_alerts[0].id}",
    )
    assert alert_repo.list_user_alerts(777) == []
    assert "removido" in remove_reply.lower()

    await bot.handle_incoming_text(user_id=777, text="Tem SSD 1TB?")
    assert parser.seen_texts == ["Tem SSD 1TB?"]


async def test_bot_service_supports_optional_price_on_alerta_command() -> None:
    """Allow creating alerts without a price (e.g. /alerta fone bluetooth) and reject invalid zero prices."""
    bot = PromoBotService(
        offer_repo=FakeOfferRepository(),  # type: ignore[arg-type]
        alert_repo=FakeAlertRepository(),  # type: ignore[arg-type]
        intent_parser=FakeQueryIntentParser(OfferSearchQuery()),
    )

    reply_no_price = await bot.handle_incoming_text(
        user_id=777,
        text="/alerta fone bluetooth",
    )
    assert "qualquer promoção" in reply_no_price
    assert "fone bluetooth" in reply_no_price

    reply_quoted = await bot.handle_incoming_text(
        user_id=777,
        text='/alerta "rtx 4060"',
    )
    assert "rtx 4060" in reply_quoted

    reply_bad_zero = await bot.handle_incoming_text(
        user_id=777,
        text="/alerta monitor 0",
    )
    assert "Uso correto" in reply_bad_zero

    list_reply = await bot.handle_incoming_text(user_id=777, text="/alertas")
    assert "qualquer preço" in list_reply
    assert len(bot.alert_repo.list_user_alerts(777)) == 2


async def test_telegram_bot_adapter_raises_flood_wait_on_429() -> None:
    """Translate Telegram HTTP 429 retry_after into FloodWaitError."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"ok": False, "parameters": {"retry_after": 3.5}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        adapter = TelegramBotAdapter(
            bot_token="123456:ABC-DEF",
            http_client=http_client,
        )
        with pytest.raises(FloodWaitError) as exc_info:
            await adapter.send_message(user_id=777, text="Alerta")

    assert exc_info.value.retry_after == 3.5


async def test_telegram_bot_adapter_enforces_user_allowlist_and_polls(
    sample_offer: ExtractedOffer,
) -> None:
    """Allow /id for anyone, block unauthorized users, and process authorized updates."""
    sent_payloads: list[dict[str, object]] = []

    updates_batch = [
        {
            "update_id": 10,
            "message": {
                "chat": {"id": 999, "type": "private"},
                "from": {"id": 999},
                "text": "/id",
            },
        },
        {
            "update_id": 11,
            "message": {
                "chat": {"id": 999, "type": "private"},
                "from": {"id": 999},
                "text": "Tem Nitro V15?",
            },
        },
        {
            "update_id": 12,
            "message": {
                "chat": {"id": 777, "type": "private"},
                "from": {"id": 777},
                "text": "Tem Nitro V15?",
            },
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if str(request.url).endswith("/getUpdates"):
            return httpx.Response(200, json={"ok": True, "result": updates_batch})
        if str(request.url).endswith("/sendMessage"):
            sent_payloads.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        return httpx.Response(404)

    bot_service = PromoBotService(
        offer_repo=FakeOfferRepository([sample_offer]),  # type: ignore[arg-type]
        alert_repo=FakeAlertRepository(),  # type: ignore[arg-type]
        intent_parser=FakeQueryIntentParser(OfferSearchQuery(product_keyword="Nitro V15")),
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        adapter = TelegramBotAdapter(
            bot_token="123456:ABC-DEF",
            bot_service=bot_service,
            allowed_user_ids={777},
            http_client=http_client,
        )
        next_offset = await adapter.poll_once()

    assert next_offset == 13
    assert len(sent_payloads) == 3
    assert sent_payloads[0]["chat_id"] == 999
    assert "999" in str(sent_payloads[0]["text"])
    assert sent_payloads[1]["chat_id"] == 999
    assert "não autorizado" in str(sent_payloads[1]["text"]).lower()
    assert sent_payloads[2]["chat_id"] == 777
    assert sample_offer.url in str(sent_payloads[2]["text"])


async def test_userbot_adapter_extracts_hidden_urls_and_enqueues_monitored_chat(
    tmp_path: Path,
) -> None:
    """Append hidden entity/button URLs and push monitored group events onto the queue."""
    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue(maxsize=5)
    ingestion = PromoIngestionService({-100111222333}, queue)
    fake_telethon_client = SimpleNamespace()

    adapter = TelethonUserBotAdapter(
        api_id=12345,
        api_hash="0123456789abcdef0123456789abcdef",
        session_path=tmp_path / "userbot",
        ingestion_service=ingestion,
        client=fake_telethon_client,  # type: ignore[arg-type]
    )

    fake_event = SimpleNamespace(
        chat_id=-100111222333,
        id=501,
        raw_text="🔥 Placa RX 6600 por R$ 1.299,90! Compre aqui",
        date=datetime(2026, 12, 15, 22, 0, 0, tzinfo=UTC),
        message=SimpleNamespace(
            entities=[SimpleNamespace(url="https://example.com/rx6600-entity")],
            buttons=[[SimpleNamespace(url="https://example.com/rx6600-btn")]],
        ),
    )

    assert "https://example.com/rx6600-entity" in extract_full_message_text(fake_event)
    assert "https://example.com/rx6600-btn" in extract_full_message_text(fake_event)

    queued = await adapter.handle_telethon_event(fake_event)
    assert queued is True
    item = await queue.get()
    assert item.trace_id == "-100111222333:501"
    assert "https://example.com/rx6600-entity" in item.text

    ignored_event = SimpleNamespace(
        chat_id=-100999999999,
        id=502,
        raw_text="Outro grupo R$ 100",
        date=datetime(2026, 12, 15, 22, 1, 0, tzinfo=UTC),
        message=SimpleNamespace(entities=[], buttons=[]),
    )
    assert await adapter.handle_telethon_event(ignored_event) is False
