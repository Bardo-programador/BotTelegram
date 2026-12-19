"""Tests for deterministic IE query parsing, embeddings, and hybrid SQLite search."""

import asyncio
import json
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx

from bot_telegram.adapters.llm_client import OllamaEmbeddingClient
from bot_telegram.alerts import PriceAlertWatcher
from bot_telegram.bot import PromoBotService
from bot_telegram.cleaner import normalize_offer_url
from bot_telegram.extractor import OfferExtractor
from bot_telegram.main import backfill_missing_alert_embeddings, backfill_missing_embeddings
from bot_telegram.models import ExtractedOffer, OfferSearchQuery, PriceAlert, RawPromoMessage
from bot_telegram.query_ie import DeterministicQueryIntentParser, extract_search_query_ie
from bot_telegram.repository import AlertRepository, OfferRepository
from bot_telegram.worker import PromoPipelineWorker
from tests.conftest import FakeLLMClient, FakeTelegramNotifier


class FakeEmbeddingClient:
    """Deterministic toy embedder placing cooling/fan items in one direction and phones orthogonal."""

    def __init__(self, mapping: dict[str, list[float]]) -> None:
        self.mapping = mapping

    async def embed_text(self, text: str) -> list[float]:
        lowered = text.lower()
        for key, vec in self.mapping.items():
            if key in lowered:
                return vec
        return [0.0, 0.0, 1.0]


def test_deterministic_ie_extracts_product_price_store_and_coupon() -> None:
    """Extract clean product query and structured filters without calling an LLM."""
    q1 = extract_search_query_ie("Tem ventoinha para pc em promoção?")
    assert q1 == OfferSearchQuery(product_keyword="ventoinha para pc")

    q2 = extract_search_query_ie(
        "Tem algum monitor 144hz na Kabum até 900 reais com cupom?"
    )
    assert q2 == OfferSearchQuery(
        product_keyword="monitor 144hz",
        store="Kabum",
        max_price=Decimal("900"),
        only_with_coupon=True,
    )

    q3 = extract_search_query_ie("Placa de vídeo abaixo de R$ 1.500,50 na Pichau")
    assert q3 == OfferSearchQuery(
        product_keyword="Placa de vídeo",
        store="Pichau",
        max_price=Decimal("1500.50"),
    )

    q4 = extract_search_query_ie("Ofertas com cupom GAMER200")
    assert q4.coupon_keyword == "GAMER200"


async def test_ollama_embedding_client_calls_api_embed() -> None:
    """Send text to Ollama /api/embed and parse returned float vector."""
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"embeddings": [[0.25, -0.5, 0.75]]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OllamaEmbeddingClient(model="bge-m3", http_client=http_client)
        vec = await client.embed_text("ventoinha para pc")

    assert captured["url"] == "http://127.0.0.1:11434/api/embed"
    assert vec == [0.25, -0.5, 0.75]


async def test_hybrid_semantic_search_matches_cross_lingual_and_migrates_legacy_db(
    sqlite_db_path: Path,
) -> None:
    """Migrate legacy offers table, backfill embeddings, and rank semantic PT->EN match."""
    with sqlite3.connect(sqlite_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE offers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product TEXT NOT NULL,
                price_cash REAL NOT NULL,
                price_installment REAL,
                installments_count INTEGER,
                coupon TEXT,
                store TEXT,
                url TEXT NOT NULL,
                source_chat_id INTEGER,
                source_message_id INTEGER,
                received_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            INSERT INTO offers (product, price_cash, url, source_chat_id, source_message_id, received_at)
            VALUES ('Apple iPhone 16e de 128 GB', 3035.0, 'https://amzn.to/iphone', -100, 1, '2026-12-15T20:00:00Z'),
                   ('Kit 5 Fans Arctic P12 Pro PST 120mm PWM Preto', 249.0, 'https://example.com/arctic', -100, 2, '2026-12-15T20:01:00Z')
            """
        )

    offer_repo = OfferRepository(sqlite_db_path)
    alert_repo = AlertRepository(sqlite_db_path)
    offer_repo.init_db()
    alert_repo.init_db()

    embedder = FakeEmbeddingClient(
        {
            "ventoinha": [0.95, 0.05, 0.0],
            "fans": [0.92, 0.08, 0.0],
            "iphone": [0.0, 1.0, 0.0],
        }
    )

    backfilled = await backfill_missing_embeddings(offer_repo, embedder)
    assert backfilled == 2
    assert offer_repo.list_offers_missing_embeddings() == []

    bot = PromoBotService(
        offer_repo=offer_repo,
        alert_repo=alert_repo,
        intent_parser=DeterministicQueryIntentParser(),
        embedder=embedder,
        min_similarity=0.55,
    )

    reply = await bot.handle_search_message(
        user_id=777,
        text="Tem ventoinha para pc em promoção?",
    )

    assert "Kit 5 Fans Arctic P12" in reply
    assert "Apple iPhone" not in reply

    too_cheap_reply = await bot.handle_search_message(
        user_id=777,
        text="Tem ventoinha para pc até 100 reais?",
    )
    assert "Nenhum resultado" in too_cheap_reply


def test_normalize_offer_url_strips_tracking_params() -> None:
    """Strip UTM, affiliate tags, fragments, and trailing slashes when normalizing URLs."""
    u1 = "HTTPS://Example.COM/produto/123/?utm_source=tg&tag=promo-20&ref=abc#top"
    u2 = "https://example.com/produto/123?id=99&utm_medium=social"
    u3 = "https://example.com/produto/123/?id=99"

    assert normalize_offer_url(u1) == "https://example.com/produto/123"
    assert normalize_offer_url(u2) == normalize_offer_url(u3)


def test_offer_repository_deduplicates_cross_group_url_and_semantic_reposts(
    sqlite_db_path: Path,
) -> None:
    """Deduplicate cross-group reposts by normalized URL or semantic title at same price, but allow price drops."""
    repo = OfferRepository(sqlite_db_path)
    repo.init_db()

    q30_group_a = ExtractedOffer(
        product="Fone de Ouvido soundcore Q30 Anker Bluetooth ANC Híbrido Ativo",
        price_cash=Decimal("363.84"),
        url="https://amzn.to/3TJPYYu?utm_source=groupA",
        source_chat_id=-100111,
        source_message_id=10,
    )
    q30_same_url_group_b = ExtractedOffer(
        product="Headphone Anker Q30",
        price_cash=Decimal("363.84"),
        url="https://amzn.to/3TJPYYu?tag=groupB",
        source_chat_id=-100222,
        source_message_id=20,
    )
    q30_diff_url_group_c = ExtractedOffer(
        product="Fone de Ouvido soundcore Q30",
        price_cash=Decimal("363.84"),
        url="https://ofertalink.com.br/Amazon/KXLeGph",
        source_chat_id=-100333,
        source_message_id=30,
    )
    q30_price_drop_group_c = ExtractedOffer(
        product="Fone de Ouvido soundcore Q30",
        price_cash=Decimal("319.90"),
        url="https://ofertalink.com.br/Amazon/KXLeGph",
        source_chat_id=-100333,
        source_message_id=31,
    )

    vec_a = [0.95, 0.05, 0.0]
    vec_c = [0.94, 0.06, 0.0]  # cosine > 0.99

    assert repo.save_offer(q30_group_a, embedding=vec_a) is not None
    assert repo.save_offer(q30_same_url_group_b, embedding=[0.1, 0.9, 0.0]) is None
    assert repo.save_offer(q30_diff_url_group_c, embedding=vec_c) is None
    assert repo.save_offer(q30_price_drop_group_c, embedding=vec_c) is not None

    stored = repo.search_offers(OfferSearchQuery(product_keyword="Q30"))
    assert len(stored) == 2
    assert {o.price_cash for o in stored} == {Decimal("363.84"), Decimal("319.90")}


async def test_semantic_alert_notifies_on_cross_lingual_match_and_skips_cross_group_dup(
    sqlite_db_path: Path,
) -> None:
    """Trigger alert on 'ventoinha' for 'Kit 5 Fans Arctic P12' and avoid notifying twice on cross-group repost."""
    offer_repo = OfferRepository(sqlite_db_path)
    alert_repo = AlertRepository(sqlite_db_path)
    offer_repo.init_db()
    alert_repo.init_db()

    embedder = FakeEmbeddingClient(
        {
            "ventoinha": [0.95, 0.05, 0.0],
            "fans": [0.92, 0.08, 0.0],
        }
    )

    bot = PromoBotService(
        offer_repo=offer_repo,
        alert_repo=alert_repo,
        intent_parser=DeterministicQueryIntentParser(),
        embedder=embedder,
    )
    await bot.handle_incoming_text(user_id=777, text="/alerta ventoinha 300")

    # Also test alert backfill on an alert inserted without embedding
    alert_repo.create_alert(
        PriceAlert(user_id=888, product_keyword="ventoinha", target_price=None)
    )
    backfilled = await backfill_missing_alert_embeddings(alert_repo, embedder)
    assert backfilled == 1

    payload = json.dumps(
        {
            "product": "Kit 5 Fans Arctic P12 Pro PST 120mm PWM Preto",
            "price_cash": "249.00",
            "url": "https://ofertalink.com.br/Terabyte/gufu9SA",
        }
    )
    notifier = FakeTelegramNotifier()
    worker = PromoPipelineWorker(
        queue=asyncio.Queue(maxsize=10),
        extractor=OfferExtractor(FakeLLMClient(payload)),
        offer_repo=offer_repo,
        alert_watcher=PriceAlertWatcher(
            alert_repo=alert_repo,
            notifier=notifier,
            min_similarity=0.58,
        ),
        embedder=embedder,
    )

    msg_group_1 = RawPromoMessage(
        chat_id=-100111,
        message_id=1,
        text="Kit 5 Fans Arctic P12 R$ 249,00 https://ofertalink.com.br/Terabyte/gufu9SA",
        received_at=datetime.now(UTC),
    )
    msg_group_2 = RawPromoMessage(
        chat_id=-100222,
        message_id=2,
        text="Kit 5 Fans Arctic P12 R$ 249,00 https://terabyte.com/gufu9SA",
        received_at=datetime.now(UTC),
    )

    first_id = await worker.process_message(msg_group_1)
    second_id = await worker.process_message(msg_group_2)

    assert first_id is not None
    assert second_id is None  # cross-group semantic duplicate suppressed
    # Notified both users (777 with <=300 and 888 without price limit) exactly once each
    assert [uid for uid, _ in notifier.sent_messages] == [777, 888]

