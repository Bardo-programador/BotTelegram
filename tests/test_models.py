"""Tests for Pydantic v2 data schemas in bot_telegram.models."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from bot_telegram.models import (
    ExtractedOffer,
    OfferSearchQuery,
    PriceAlert,
    RawPromoMessage,
)


def test_extracted_offer_valid_creation() -> None:
    """Accept valid offer with Decimal prices, coupon, store, and HTTP URL."""
    offer = ExtractedOffer(
        product="  SSD NVMe 1TB Kingston  ",
        price_cash=Decimal("389.90"),
        price_installment=Decimal("429.90"),
        installments_count=10,
        coupon="SSD50",
        store="Amazon",
        url="  https://example.com/ssd-1tb  ",
        source_chat_id=-10012345,
        source_message_id=77,
    )

    assert offer.product == "SSD NVMe 1TB Kingston"
    assert offer.price_cash == Decimal("389.90")
    assert offer.coupon == "SSD50"
    assert offer.url == "https://example.com/ssd-1tb"


def test_raw_promo_message_trace_id_format() -> None:
    """Format trace_id as '<chat_id>:<message_id>'."""
    msg = RawPromoMessage(
        chat_id=-100999888,
        message_id=42,
        text="Oferta teste",
        received_at=datetime(2026, 12, 10, 18, 0, tzinfo=UTC),
    )

    assert msg.trace_id == "-100999888:42"


@pytest.mark.parametrize("bad_price", [Decimal("0"), Decimal("-10.50")])
def test_extracted_offer_rejects_non_positive_price_cash(bad_price: Decimal) -> None:
    """Reject zero or negative cash prices."""
    with pytest.raises(ValidationError):
        ExtractedOffer(
            product="Mouse Sem Fio",
            price_cash=bad_price,
            url="https://example.com/mouse",
        )


@pytest.mark.parametrize(
    ("product", "url"),
    [
        ("", "https://example.com/item"),
        ("   ", "https://example.com/item"),
        ("Teclado Mecânico", "ftp://example.com/item"),
        ("Teclado Mecânico", "not-a-url"),
    ],
)
def test_extracted_offer_rejects_blank_product_or_non_http_url(
    product: str,
    url: str,
) -> None:
    """Reject blank product names and non-HTTP/HTTPS URLs."""
    with pytest.raises(ValidationError):
        ExtractedOffer(
            product=product,
            price_cash=Decimal("199.90"),
            url=url,
        )


@pytest.mark.parametrize("bad_target", [Decimal("0"), Decimal("-1.00")])
def test_price_alert_rejects_non_positive_target_price(bad_target: Decimal) -> None:
    """Reject zero or negative target prices on PriceAlert."""
    with pytest.raises(ValidationError):
        PriceAlert(
            user_id=12345,
            product_keyword="RX 6600",
            target_price=bad_target,
        )


def test_offer_search_query_defaults_and_validation() -> None:
    """Provide sensible defaults and enforce max_price > 0 when set."""
    default_query = OfferSearchQuery()
    assert default_query.product_keyword is None
    assert default_query.coupon_keyword is None
    assert default_query.store is None
    assert default_query.max_price is None
    assert default_query.only_with_coupon is False

    with pytest.raises(ValidationError):
        OfferSearchQuery(max_price=Decimal("0"))
