"""Shared pytest fixtures and test doubles for BotTelegram."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from bot_telegram.alerts import FloodWaitError
from bot_telegram.models import (
    ExtractedOffer,
    OfferSearchQuery,
    PriceAlert,
    RawPromoMessage,
)


@pytest.fixture
def promo_notebook_msg() -> RawPromoMessage:
    """Return a realistic laptop promo message in Brazilian Portuguese."""
    return RawPromoMessage(
        chat_id=-100111222333,
        message_id=101,
        text=(
            "🔥 Notebook Gamer Acer Nitro V15 RTX 3050\n"
            "💰 R$ 4.299,00 no Pix (ou 10x de R$ 479,90)\n"
            "🎟️ Cupom: GAMER200\n"
            "🏪 Loja: Kabum\n"
            "🔗 https://example.com/ofertas/nitro-v15"
        ),
        received_at=datetime(2026, 12, 10, 18, 0, 0, tzinfo=UTC),
    )


@pytest.fixture
def promo_gpu_msg() -> RawPromoMessage:
    """Return a realistic GPU promo message."""
    return RawPromoMessage(
        chat_id=-100111222333,
        message_id=102,
        text=(
            "Placa de Video Radeon RX 6600 8GB\n"
            "Por R$ 1.299,90 a vista com cupom GPU100 na Pichau\n"
            "https://example.com/ofertas/rx-6600"
        ),
        received_at=datetime(2026, 12, 10, 18, 5, 0, tzinfo=UTC),
    )


@pytest.fixture
def promo_earbuds_msg() -> RawPromoMessage:
    """Return a realistic earbuds promo message without a coupon."""
    return RawPromoMessage(
        chat_id=-100444555666,
        message_id=205,
        text=(
            "Fone Bluetooth TWS ANC\n"
            "Apenas R$ 189,00 na Amazon\n"
            "https://example.com/ofertas/fone-tws"
        ),
        received_at=datetime(2026, 12, 10, 18, 10, 0, tzinfo=UTC),
    )


@pytest.fixture
def noise_messages() -> list[str]:
    """Return non-offer group messages that should be filtered out."""
    return [
        "",
        "Bom dia pessoal!",
        "Alguém sabe se essa loja entrega rápido?",
        "🔥🔥🔥",
    ]


@pytest.fixture
def sample_offer() -> ExtractedOffer:
    """Return a valid ExtractedOffer instance."""
    return ExtractedOffer(
        product="Notebook Gamer Acer Nitro V15",
        price_cash=Decimal("4299.00"),
        price_installment=Decimal("4799.00"),
        installments_count=10,
        coupon="GAMER200",
        store="Kabum",
        url="https://example.com/ofertas/nitro-v15",
        source_chat_id=-100111222333,
        source_message_id=101,
    )


@pytest.fixture
def sample_alert() -> PriceAlert:
    """Return a valid active PriceAlert instance."""
    return PriceAlert(
        id=1,
        user_id=987654,
        product_keyword="Nitro V15",
        target_price=Decimal("4500.00"),
        active=True,
        created_at=datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC),
    )


@pytest.fixture
def sqlite_db_path(tmp_path: Path) -> Path:
    """Return an isolated temporary SQLite database path."""
    return tmp_path / "bot_telegram.db"


class FakeLLMClient:
    """Controllable async LLM test double returning canned responses or raising errors."""

    def __init__(self, outcome: str | Exception) -> None:
        self.outcome = outcome
        self.prompts: list[str] = []

    async def complete_json(self, prompt: str) -> str:
        """Record prompt and return configured JSON string or raise configured exception."""
        self.prompts.append(prompt)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class FakeTelegramNotifier:
    """Async notifier test double that records deliveries and can simulate FloodWaitError."""

    def __init__(self, flood_wait_seconds_once: float | None = None) -> None:
        self._flood_wait_seconds_once = flood_wait_seconds_once
        self.attempts = 0
        self.sent_messages: list[tuple[int, str]] = []

    async def send_message(self, user_id: int, text: str) -> None:
        """Simulate sending a message or raise FloodWaitError on the first attempt."""
        self.attempts += 1
        if self._flood_wait_seconds_once is not None:
            delay = self._flood_wait_seconds_once
            self._flood_wait_seconds_once = None
            raise FloodWaitError(retry_after=delay)
        self.sent_messages.append((user_id, text))


class FakeQueryIntentParser:
    """Test double implementing QueryIntentParserProtocol."""

    def __init__(self, parsed_query: OfferSearchQuery) -> None:
        self.parsed_query = parsed_query
        self.seen_texts: list[str] = []

    async def parse_query(self, user_text: str) -> OfferSearchQuery:
        """Record user_text and return the preconfigured OfferSearchQuery."""
        self.seen_texts.append(user_text)
        return self.parsed_query


class FakeOfferRepository:
    """In-memory test double matching OfferRepository methods for isolated unit tests."""

    def __init__(self, offers: list[ExtractedOffer] | None = None) -> None:
        self.offers = list(offers or [])
        self.last_query: OfferSearchQuery | None = None

    def init_db(self) -> None:
        """No-op init for in-memory fake."""

    def save_offer(self, offer: ExtractedOffer) -> int | None:
        """Append offer and return synthetic row ID."""
        self.offers.append(offer)
        return len(self.offers)

    def search_offers(self, query: OfferSearchQuery) -> list[ExtractedOffer]:
        """Filter stored offers in memory using OfferSearchQuery rules."""
        self.last_query = query
        results: list[ExtractedOffer] = []
        for offer in self.offers:
            if query.product_keyword and query.product_keyword.lower() not in offer.product.lower():
                continue
            if query.coupon_keyword and (
                not offer.coupon or query.coupon_keyword.lower() not in offer.coupon.lower()
            ):
                continue
            if query.store and (not offer.store or query.store.lower() != offer.store.lower()):
                continue
            if query.max_price is not None and offer.price_cash > query.max_price:
                continue
            if query.only_with_coupon and not offer.coupon:
                continue
            results.append(offer)
        return results


class FakeAlertRepository:
    """In-memory test double matching AlertRepository methods for isolated unit tests."""

    def __init__(self, alerts: list[PriceAlert] | None = None) -> None:
        self.alerts = list(alerts or [])
        self._next_id = max((a.id or 0 for a in self.alerts), default=0) + 1

    def init_db(self) -> None:
        """No-op init for in-memory fake."""

    def create_alert(self, alert: PriceAlert) -> PriceAlert:
        """Assign an ID and store the alert."""
        stored = alert.model_copy(
            update={
                "id": self._next_id,
                "created_at": alert.created_at or datetime.now(UTC),
            }
        )
        self._next_id += 1
        self.alerts.append(stored)
        return stored

    def list_user_alerts(self, user_id: int) -> list[PriceAlert]:
        """Return alerts owned by user_id."""
        return [a for a in self.alerts if a.user_id == user_id]

    def list_active_alerts(self) -> list[PriceAlert]:
        """Return all active alerts."""
        return [a for a in self.alerts if a.active]

    def remove_alert(self, user_id: int, alert_id: int) -> bool:
        """Delete an alert when owned by user_id."""
        for idx, alert in enumerate(self.alerts):
            if alert.id == alert_id and alert.user_id == user_id:
                self.alerts.pop(idx)
                return True
        return False
