"""Local SQLite persistence contracts for offers and price alerts."""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import sqlite3

from bot_telegram.models import ExtractedOffer, OfferSearchQuery, PriceAlert


class OfferRepository:
    """Stores and queries extracted promotion offers in local SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def init_db(self) -> None:
        """Create offers tables and indexes if they do not exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS offers (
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
                CREATE INDEX IF NOT EXISTS idx_offers_source
                ON offers (source_chat_id, source_message_id)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_offers_product
                ON offers (product)
                """
            )

    def save_offer(self, offer: ExtractedOffer) -> int | None:
        """Persist an offer, deduplicating by source chat/message IDs; return row ID or None."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                SELECT id FROM offers
                WHERE source_chat_id = ? AND source_message_id = ?
                """,
                (offer.source_chat_id, offer.source_message_id),
            )
            row = cursor.fetchone()
            if row is not None:
                return None

            received_at = offer.received_at.isoformat() if hasattr(offer, "received_at") else None
            if received_at is None:
                received_at = datetime.now(timezone.utc).isoformat()

            conn.execute(
                """
                INSERT INTO offers (product, price_cash, price_installment, installments_count,
                                    coupon, store, url, source_chat_id, source_message_id, received_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    offer.product,
                    float(offer.price_cash),
                    float(offer.price_installment) if offer.price_installment is not None else None,
                    offer.installments_count,
                    offer.coupon,
                    offer.store,
                    offer.url,
                    offer.source_chat_id,
                    offer.source_message_id,
                    received_at,
                ),
            )
            return cursor.lastrowid

    def search_offers(self, query: OfferSearchQuery) -> list[ExtractedOffer]:
        """Search stored offers using structured filters."""
        with sqlite3.connect(self.db_path) as conn:
            if query.product_keyword:
                product_like = f"%{query.product_keyword}%"
                cursor = conn.execute(
                    """
                    SELECT id, product, price_cash, price_installment, installments_count,
                           coupon, store, url, source_chat_id, source_message_id, received_at
                    FROM offers
                    WHERE product LIKE ?
                    """,
                    (product_like,),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT id, product, price_cash, price_installment, installments_count,
                           coupon, store, url, source_chat_id, source_message_id, received_at
                    FROM offers
                    """
                )

            rows = cursor.fetchall()

            results: list[ExtractedOffer] = []
            for row in rows:
                offer_id, product, price_cash, price_installment, installments_count, \
                    coupon, store, url, source_chat_id, source_message_id, received_at = row

                if query.max_price is not None and price_cash > float(query.max_price):
                    continue

                if query.only_with_coupon and not coupon:
                    continue

                if query.coupon_keyword and coupon:
                    if query.coupon_keyword.lower() not in coupon.lower():
                        continue

                if query.store and store:
                    if query.store.lower() != store.lower():
                        continue

                results.append(
                    ExtractedOffer(
                        product=product,
                        price_cash=Decimal(str(price_cash)),
                        price_installment=Decimal(str(price_installment)) if price_installment is not None else None,
                        installments_count=installments_count,
                        coupon=coupon,
                        store=store,
                        url=url,
                        source_chat_id=source_chat_id,
                        source_message_id=source_message_id,
                    )
                )

            return results


class AlertRepository:
    """Stores and manages user price alerts in local SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def init_db(self) -> None:
        """Create alerts tables and indexes if they do not exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerts (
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
                CREATE INDEX IF NOT EXISTS idx_alerts_user
                ON alerts (user_id)
                """
            )

    def create_alert(self, alert: PriceAlert) -> PriceAlert:
        """Persist a new price alert and return it with assigned id and created_at."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                INSERT INTO alerts (user_id, product_keyword, target_price, active, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    alert.user_id,
                    alert.product_keyword,
                    float(alert.target_price),
                    1 if alert.active else 0,
                    alert.created_at.isoformat() if alert.created_at else None,
                ),
            )
            conn.commit()
            row_id = cursor.lastrowid

            stored = alert.model_copy(
                update={
                    "id": row_id,
                    "created_at": alert.created_at or datetime.now(timezone.utc),
                }
            )
            return stored

    def list_user_alerts(self, user_id: int) -> list[PriceAlert]:
        """Return alerts belonging to the specified user."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                SELECT id, user_id, product_keyword, target_price, active, created_at
                FROM alerts
                WHERE user_id = ?
                """,
                (user_id,),
            )
            rows = cursor.fetchall()

            results: list[PriceAlert] = []
            for row in rows:
                alert_id, user_id_val, product_keyword, target_price, active, created_at = row
                results.append(
                    PriceAlert(
                        id=alert_id,
                        user_id=user_id_val,
                        product_keyword=product_keyword,
                        target_price=Decimal(str(target_price)),
                        active=bool(active),
                        created_at=datetime.fromisoformat(created_at) if created_at else None,
                    )
                )
            return results

    def list_active_alerts(self) -> list[PriceAlert]:
        """Return all currently active alerts across users."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                SELECT id, user_id, product_keyword, target_price, active, created_at
                FROM alerts
                WHERE active = 1
                """
            )
            rows = cursor.fetchall()

            results: list[PriceAlert] = []
            for row in rows:
                alert_id, user_id_val, product_keyword, target_price, active, created_at = row
                results.append(
                    PriceAlert(
                        id=alert_id,
                        user_id=user_id_val,
                        product_keyword=product_keyword,
                        target_price=Decimal(str(target_price)),
                        active=bool(active),
                        created_at=datetime.fromisoformat(created_at) if created_at else None,
                    )
                )
            return results

    def remove_alert(self, user_id: int, alert_id: int) -> bool:
        """Remove an alert owned by user_id; return True if deleted, False otherwise."""
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                DELETE FROM alerts
                WHERE id = ? AND user_id = ?
                """,
                (alert_id, user_id),
            )
            conn.commit()
            return cursor.rowcount > 0
