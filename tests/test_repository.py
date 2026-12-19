"""Integration tests against temporary SQLite for OfferRepository and AlertRepository."""

from decimal import Decimal
from pathlib import Path
import sqlite3

from bot_telegram.models import ExtractedOffer, OfferSearchQuery, PriceAlert
from bot_telegram.repository import AlertRepository, OfferRepository


def test_offer_repository_saves_and_searches_by_keyword_and_max_price(
    sqlite_db_path: Path,
    sample_offer: ExtractedOffer,
) -> None:
    """Persist offers and retrieve matches filtered by keyword and max_price."""
    repo = OfferRepository(sqlite_db_path)
    repo.init_db()

    cheaper_offer = ExtractedOffer(
        product="Radeon RX 6600 8GB",
        price_cash=Decimal("1299.90"),
        store="Pichau",
        url="https://example.com/ofertas/rx-6600",
        source_chat_id=-100111222333,
        source_message_id=102,
    )
    repo.save_offer(sample_offer)
    repo.save_offer(cheaper_offer)

    results = repo.search_offers(
        OfferSearchQuery(product_keyword="RX 6600", max_price=Decimal("1500.00"))
    )

    assert len(results) == 1
    assert results[0].product == "Radeon RX 6600 8GB"


def test_offer_repository_filters_by_coupon_and_only_with_coupon(
    sqlite_db_path: Path,
    sample_offer: ExtractedOffer,
) -> None:
    """Support coupon_keyword matching and only_with_coupon filtering."""
    repo = OfferRepository(sqlite_db_path)
    repo.init_db()

    no_coupon_offer = ExtractedOffer(
        product="Fone Bluetooth TWS",
        price_cash=Decimal("189.00"),
        coupon=None,
        store="Amazon",
        url="https://example.com/ofertas/fone-tws",
        source_chat_id=-100444555666,
        source_message_id=205,
    )
    repo.save_offer(sample_offer)
    repo.save_offer(no_coupon_offer)

    with_coupon = repo.search_offers(OfferSearchQuery(only_with_coupon=True))
    assert len(with_coupon) == 1
    assert with_coupon[0].coupon == "GAMER200"

    by_coupon = repo.search_offers(OfferSearchQuery(coupon_keyword="GAMER"))
    assert len(by_coupon) == 1
    assert by_coupon[0].product == sample_offer.product


def test_offer_repository_deduplicates_source_message(
    sqlite_db_path: Path,
    sample_offer: ExtractedOffer,
) -> None:
    """Avoid storing duplicate rows for the same (source_chat_id, source_message_id)."""
    repo = OfferRepository(sqlite_db_path)
    repo.init_db()

    first_id = repo.save_offer(sample_offer)
    duplicate_id = repo.save_offer(sample_offer)
    stored = repo.search_offers(OfferSearchQuery(product_keyword="Nitro V15"))

    assert first_id is not None
    assert duplicate_id is None
    assert len(stored) == 1


def test_alert_repository_creates_and_lists_user_alerts(
    sqlite_db_path: Path,
) -> None:
    """Create alerts and list only alerts belonging to the requested user."""
    repo = AlertRepository(sqlite_db_path)
    repo.init_db()

    repo.create_alert(
        PriceAlert(user_id=101, product_keyword="RX 6600", target_price=Decimal("1350.00"))
    )
    repo.create_alert(
        PriceAlert(user_id=202, product_keyword="Monitor", target_price=Decimal("800.00"))
    )

    user_101_alerts = repo.list_user_alerts(101)

    assert len(user_101_alerts) == 1
    assert user_101_alerts[0].id is not None
    assert user_101_alerts[0].product_keyword == "RX 6600"


def test_alert_repository_removes_only_owned_alert(
    sqlite_db_path: Path,
) -> None:
    """Allow deleting own alert while refusing cross-user alert deletion."""
    repo = AlertRepository(sqlite_db_path)
    repo.init_db()

    created = repo.create_alert(
        PriceAlert(user_id=101, product_keyword="SSD 1TB", target_price=Decimal("350.00"))
    )
    assert created.id is not None

    assert repo.remove_alert(user_id=999, alert_id=created.id) is False
    assert len(repo.list_user_alerts(101)) == 1

    assert repo.remove_alert(user_id=101, alert_id=created.id) is True
    assert repo.list_user_alerts(101) == []


def test_alert_repository_migrates_not_null_target_price_and_persists_none(
    sqlite_db_path: Path,
) -> None:
    """Migrate legacy NOT NULL target_price column and allow alerts without target_price."""
    with sqlite3.connect(sqlite_db_path) as conn:
        conn.execute(
            """
            CREATE TABLE alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_keyword TEXT NOT NULL,
                target_price REAL NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO alerts (user_id, product_keyword, target_price, active, created_at)
            VALUES (101, 'Monitor', 900.0, 1, '2026-12-15T20:00:00+00:00')
            """
        )

    repo = AlertRepository(sqlite_db_path)
    repo.init_db()

    created_any_price = repo.create_alert(
        PriceAlert(user_id=101, product_keyword="Fone Bluetooth", target_price=None)
    )
    alerts = repo.list_user_alerts(101)

    assert created_any_price.id is not None
    assert created_any_price.target_price is None
    assert len(alerts) == 2
    assert alerts[0].product_keyword == "Monitor"
    assert alerts[0].target_price == Decimal("900.0")
    assert alerts[1].product_keyword == "Fone Bluetooth"
    assert alerts[1].target_price is None

