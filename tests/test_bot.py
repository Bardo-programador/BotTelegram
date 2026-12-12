"""Tests for official Telegram bot search and price-alert handlers."""

from decimal import Decimal

from bot_telegram.bot import PromoBotService
from bot_telegram.models import ExtractedOffer, OfferSearchQuery
from tests.conftest import (
    FakeAlertRepository,
    FakeOfferRepository,
    FakeQueryIntentParser,
)


async def test_bot_search_message_parses_intent_and_formats_offers(
    sample_offer: ExtractedOffer,
) -> None:
    """Convert user question into filters, query offers, and format product/price/URL."""
    offer_repo = FakeOfferRepository([sample_offer])
    alert_repo = FakeAlertRepository()
    parser = FakeQueryIntentParser(OfferSearchQuery(product_keyword="Nitro V15"))
    bot = PromoBotService(
        offer_repo=offer_repo,  # type: ignore[arg-type]
        alert_repo=alert_repo,  # type: ignore[arg-type]
        intent_parser=parser,
    )

    reply = await bot.handle_search_message(user_id=777, text="Tem algum Nitro V15 em promoção?")

    assert parser.seen_texts == ["Tem algum Nitro V15 em promoção?"]
    assert offer_repo.last_query == OfferSearchQuery(product_keyword="Nitro V15")
    assert sample_offer.product in reply
    assert sample_offer.url in reply


async def test_bot_search_message_returns_friendly_empty_notice() -> None:
    """Return a clear non-empty message when no matching offers exist."""
    offer_repo = FakeOfferRepository([])
    alert_repo = FakeAlertRepository()
    parser = FakeQueryIntentParser(OfferSearchQuery(product_keyword="RTX 4090"))
    bot = PromoBotService(
        offer_repo=offer_repo,  # type: ignore[arg-type]
        alert_repo=alert_repo,  # type: ignore[arg-type]
        intent_parser=parser,
    )

    reply = await bot.handle_search_message(user_id=777, text="Tem RTX 4090?")

    assert len(reply.strip()) > 0


def test_bot_create_and_list_alerts() -> None:
    """Persist a new price alert and list it back for the user."""
    offer_repo = FakeOfferRepository()
    alert_repo = FakeAlertRepository()
    parser = FakeQueryIntentParser(OfferSearchQuery())
    bot = PromoBotService(
        offer_repo=offer_repo,  # type: ignore[arg-type]
        alert_repo=alert_repo,  # type: ignore[arg-type]
        intent_parser=parser,
    )

    created_reply = bot.handle_create_alert(
        user_id=555,
        product_keyword="RX 6600",
        target_price=Decimal("1250.00"),
    )
    list_reply = bot.handle_list_alerts(user_id=555)

    assert "RX 6600" in created_reply
    assert "RX 6600" in list_reply
    assert len(alert_repo.list_user_alerts(555)) == 1


def test_bot_remove_alert_confirms_or_reports_not_found() -> None:
    """Confirm removal when alert belongs to user and report missing alert otherwise."""
    offer_repo = FakeOfferRepository()
    alert_repo = FakeAlertRepository()
    parser = FakeQueryIntentParser(OfferSearchQuery())
    bot = PromoBotService(
        offer_repo=offer_repo,  # type: ignore[arg-type]
        alert_repo=alert_repo,  # type: ignore[arg-type]
        intent_parser=parser,
    )

    bot.handle_create_alert(
        user_id=555,
        product_keyword="Kindle",
        target_price=Decimal("400.00"),
    )
    created_id = alert_repo.list_user_alerts(555)[0].id
    assert created_id is not None

    removed_reply = bot.handle_remove_alert(user_id=555, alert_id=created_id)
    missing_reply = bot.handle_remove_alert(user_id=555, alert_id=9999)

    assert alert_repo.list_user_alerts(555) == []
    assert len(removed_reply.strip()) > 0
    assert missing_reply != removed_reply
