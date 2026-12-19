"""Local SQLite persistence contracts for offers and price alerts."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from bot_telegram.cleaner import normalize_offer_url
from bot_telegram.embeddings import cosine_similarity, hybrid_similarity_score
from bot_telegram.models import ExtractedOffer, OfferSearchQuery, PriceAlert


def _configure_connection(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and busy timeout."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _serialize_embedding(embedding: list[float] | None) -> str | None:
    if not embedding:
        return None
    return json.dumps([round(float(val), 6) for val in embedding])


def _deserialize_embedding(raw: str | None) -> list[float] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(parsed, list) and parsed:
        return [float(x) for x in parsed]
    return None


class OfferRepository:
    """Stores and queries extracted promotion offers in local SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        return _configure_connection(self.db_path)

    def init_db(self) -> None:
        """Create offers tables, migrate missing columns, and create indexes."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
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
                    normalized_url TEXT,
                    source_chat_id INTEGER,
                    source_message_id INTEGER,
                    received_at TEXT NOT NULL,
                    embedding TEXT
                )
                """
            )
            columns = {
                str(row[1])
                for row in conn.execute("PRAGMA table_info(offers)").fetchall()
            }
            if "embedding" not in columns:
                conn.execute("ALTER TABLE offers ADD COLUMN embedding TEXT")
            if "normalized_url" not in columns:
                conn.execute("ALTER TABLE offers ADD COLUMN normalized_url TEXT")

            missing_norm_rows = conn.execute(
                "SELECT id, url FROM offers WHERE normalized_url IS NULL OR normalized_url = ''"
            ).fetchall()
            for row_id, url in missing_norm_rows:
                conn.execute(
                    "UPDATE offers SET normalized_url = ? WHERE id = ?",
                    (normalize_offer_url(str(url)), int(row_id)),
                )

            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_offers_source_unique
                ON offers (source_chat_id, source_message_id)
                WHERE source_chat_id IS NOT NULL AND source_message_id IS NOT NULL
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_offers_product
                ON offers (product)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_offers_norm_url
                ON offers (normalized_url)
                """
            )

    def save_offer(
        self,
        offer: ExtractedOffer,
        embedding: list[float] | None = None,
        *,
        cross_group_similarity: float = 0.80,
        dedup_window_hours: int = 24,
    ) -> int | None:
        """Persist an offer, deduplicating exact messages and cross-group reposts."""
        now = datetime.now(timezone.utc)
        received_at = now.isoformat()
        normalized_url = normalize_offer_url(offer.url)
        embedding_json = _serialize_embedding(embedding)
        price_val = float(offer.price_cash)

        with self._connect() as conn:
            if offer.source_chat_id is not None and offer.source_message_id is not None:
                existing = conn.execute(
                    """
                    SELECT id FROM offers
                    WHERE source_chat_id = ? AND source_message_id = ?
                    """,
                    (offer.source_chat_id, offer.source_message_id),
                ).fetchone()
                if existing is not None:
                    return None

            if offer.source_chat_id is not None and dedup_window_hours > 0:
                cutoff = (now - timedelta(hours=dedup_window_hours)).isoformat()

                # Cross-group URL deduplication at same price
                url_dup = conn.execute(
                    """
                    SELECT id FROM offers
                    WHERE source_chat_id IS NOT NULL
                      AND source_chat_id != ?
                      AND normalized_url = ?
                      AND ABS(price_cash - ?) <= 0.01
                      AND received_at >= ?
                    LIMIT 1
                    """,
                    (offer.source_chat_id, normalized_url, price_val, cutoff),
                ).fetchone()
                if url_dup is not None:
                    return None

                # Cross-group semantic title deduplication at same price
                if embedding:
                    candidate_rows = conn.execute(
                        """
                        SELECT embedding FROM offers
                        WHERE source_chat_id IS NOT NULL
                          AND source_chat_id != ?
                          AND ABS(price_cash - ?) <= 0.01
                          AND received_at >= ?
                          AND embedding IS NOT NULL
                        ORDER BY id DESC
                        LIMIT 100
                        """,
                        (offer.source_chat_id, price_val, cutoff),
                    ).fetchall()
                    for (raw_existing_vec,) in candidate_rows:
                        existing_vec = _deserialize_embedding(raw_existing_vec)
                        if existing_vec is not None and (
                            cosine_similarity(embedding, existing_vec)
                            >= cross_group_similarity
                        ):
                            return None

            insert_cursor = conn.execute(
                """
                INSERT INTO offers (
                    product, price_cash, price_installment, installments_count,
                    coupon, store, url, normalized_url,
                    source_chat_id, source_message_id, received_at, embedding
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    offer.product,
                    price_val,
                    float(offer.price_installment)
                    if offer.price_installment is not None
                    else None,
                    offer.installments_count,
                    offer.coupon,
                    offer.store,
                    offer.url,
                    normalized_url,
                    offer.source_chat_id,
                    offer.source_message_id,
                    received_at,
                    embedding_json,
                ),
            )
            return insert_cursor.lastrowid

    def list_offers_missing_embeddings(self) -> list[tuple[int, str]]:
        """Return (id, product) pairs for rows whose embedding column is NULL."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, product
                FROM offers
                WHERE embedding IS NULL OR TRIM(embedding) = ''
                ORDER BY id ASC
                """
            ).fetchall()
        return [(int(row_id), str(product)) for row_id, product in rows]

    def update_offer_embedding(self, offer_id: int, embedding: list[float]) -> None:
        """Store or update the embedding vector for an existing offer row."""
        embedding_json = _serialize_embedding(embedding)
        if embedding_json is None:
            return
        with self._connect() as conn:
            conn.execute(
                "UPDATE offers SET embedding = ? WHERE id = ?",
                (embedding_json, offer_id),
            )

    def search_offers(
        self,
        query: OfferSearchQuery,
        *,
        query_embedding: list[float] | None = None,
        min_similarity: float = 0.56,
        limit: int = 500,
    ) -> list[ExtractedOffer]:
        """Search stored offers using SQL hard filters plus optional semantic ranking."""
        use_semantic = bool(query_embedding and query.product_keyword)

        clauses: list[str] = []
        params: list[object] = []

        if query.product_keyword and not use_semantic:
            clauses.append("LOWER(product) LIKE LOWER(?)")
            params.append(f"%{query.product_keyword.strip()}%")

        if query.max_price is not None:
            clauses.append("price_cash <= ?")
            params.append(float(query.max_price))

        if query.only_with_coupon:
            clauses.append("coupon IS NOT NULL AND TRIM(coupon) != ''")

        if query.coupon_keyword:
            clauses.append("coupon IS NOT NULL AND LOWER(coupon) LIKE LOWER(?)")
            params.append(f"%{query.coupon_keyword.strip()}%")

        if query.store:
            clauses.append("store IS NOT NULL AND LOWER(store) = LOWER(?)")
            params.append(query.store.strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, product, price_cash, price_installment, installments_count,
                   coupon, store, url, source_chat_id, source_message_id, embedding
            FROM offers
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
        """
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        if not use_semantic:
            return [self._row_to_offer(row) for row in rows]

        assert query_embedding is not None and query.product_keyword is not None
        scored: list[tuple[float, int, ExtractedOffer]] = []
        for row in rows:
            row_id = int(row[0])
            product_text = str(row[1])
            product_vec = _deserialize_embedding(row[10])
            score = hybrid_similarity_score(
                query_text=query.product_keyword,
                product_text=product_text,
                query_embedding=query_embedding,
                product_embedding=product_vec,
            )
            if score >= min_similarity:
                scored.append((score, row_id, self._row_to_offer(row)))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [offer for _, _, offer in scored]

    @staticmethod
    def _row_to_offer(row: tuple[object, ...]) -> ExtractedOffer:
        (
            _row_id,
            product,
            price_cash,
            price_installment,
            installments_count,
            coupon,
            store,
            url,
            source_chat_id,
            source_message_id,
            _embedding,
        ) = row
        return ExtractedOffer(
            product=str(product),
            price_cash=Decimal(str(price_cash)),
            price_installment=(
                Decimal(str(price_installment))
                if price_installment is not None
                else None
            ),
            installments_count=(
                int(installments_count)  # type: ignore[arg-type]
                if installments_count is not None
                else None
            ),
            coupon=str(coupon) if coupon is not None else None,
            store=str(store) if store is not None else None,
            url=str(url),
            source_chat_id=int(source_chat_id) if source_chat_id is not None else None,  # type: ignore[arg-type]
            source_message_id=(
                int(source_message_id) if source_message_id is not None else None  # type: ignore[arg-type]
            ),
        )


class AlertRepository:
    """Stores and manages user price alerts in local SQLite."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        return _configure_connection(self.db_path)

    def init_db(self) -> None:
        """Create alerts tables, migrate columns if needed, and create indexes."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    product_keyword TEXT NOT NULL,
                    target_price REAL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT,
                    embedding TEXT
                )
                """
            )
            col_info = conn.execute("PRAGMA table_info(alerts)").fetchall()
            col_names = {str(col[1]) for col in col_info}
            target_notnull = any(
                str(col[1]) == "target_price" and int(col[3]) == 1
                for col in col_info
            )
            if target_notnull:
                conn.execute(
                    """
                    CREATE TABLE alerts_new (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        product_keyword TEXT NOT NULL,
                        target_price REAL,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT,
                        embedding TEXT
                    )
                    """
                )
                has_emb = "embedding" in col_names
                select_emb = "embedding" if has_emb else "NULL"
                conn.execute(
                    f"""
                    INSERT INTO alerts_new (
                        id, user_id, product_keyword, target_price, active, created_at, embedding
                    )
                    SELECT id, user_id, product_keyword, target_price, active, created_at, {select_emb}
                    FROM alerts
                    """
                )
                conn.execute("DROP TABLE alerts")
                conn.execute("ALTER TABLE alerts_new RENAME TO alerts")
            elif "embedding" not in col_names:
                conn.execute("ALTER TABLE alerts ADD COLUMN embedding TEXT")

            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_alerts_user
                ON alerts (user_id)
                """
            )

    @staticmethod
    def _row_to_alert(row: tuple[object, ...]) -> PriceAlert:
        alert_id, user_id_val, product_keyword, target_price, active, created_at = row[:6]
        return PriceAlert(
            id=int(alert_id),  # type: ignore[arg-type]
            user_id=int(user_id_val),  # type: ignore[arg-type]
            product_keyword=str(product_keyword),
            target_price=(
                Decimal(str(target_price)) if target_price is not None else None
            ),
            active=bool(active),
            created_at=(
                datetime.fromisoformat(str(created_at)) if created_at else None
            ),
        )

    def create_alert(
        self,
        alert: PriceAlert,
        embedding: list[float] | None = None,
    ) -> PriceAlert:
        """Persist a new price alert (and optional embedding) and return it with id."""
        created_at = alert.created_at or datetime.now(timezone.utc)
        embedding_json = _serialize_embedding(embedding)
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO alerts (
                    user_id, product_keyword, target_price, active, created_at, embedding
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    alert.user_id,
                    alert.product_keyword,
                    float(alert.target_price)
                    if alert.target_price is not None
                    else None,
                    1 if alert.active else 0,
                    created_at.isoformat(),
                    embedding_json,
                ),
            )
            row_id = cursor.lastrowid

        return alert.model_copy(update={"id": row_id, "created_at": created_at})

    def list_alerts_missing_embeddings(self) -> list[tuple[int, str]]:
        """Return (id, product_keyword) pairs for active alerts without an embedding."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, product_keyword
                FROM alerts
                WHERE active = 1 AND (embedding IS NULL OR TRIM(embedding) = '')
                ORDER BY id ASC
                """
            ).fetchall()
        return [(int(row_id), str(keyword)) for row_id, keyword in rows]

    def update_alert_embedding(self, alert_id: int, embedding: list[float]) -> None:
        """Store or update the embedding vector for an existing alert row."""
        embedding_json = _serialize_embedding(embedding)
        if embedding_json is None:
            return
        with self._connect() as conn:
            conn.execute(
                "UPDATE alerts SET embedding = ? WHERE id = ?",
                (embedding_json, alert_id),
            )

    def list_user_alerts(self, user_id: int) -> list[PriceAlert]:
        """Return alerts belonging to the specified user."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, product_keyword, target_price, active, created_at
                FROM alerts
                WHERE user_id = ?
                ORDER BY id ASC
                """,
                (user_id,),
            ).fetchall()
        return [self._row_to_alert(row) for row in rows]

    def list_active_alerts(self) -> list[PriceAlert]:
        """Return all currently active alerts across users."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, product_keyword, target_price, active, created_at
                FROM alerts
                WHERE active = 1
                ORDER BY id ASC
                """
            ).fetchall()
        return [self._row_to_alert(row) for row in rows]

    def list_active_alerts_with_embeddings(
        self,
    ) -> list[tuple[PriceAlert, list[float] | None]]:
        """Return active alerts paired with their deserialized keyword embeddings."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, product_keyword, target_price, active, created_at, embedding
                FROM alerts
                WHERE active = 1
                ORDER BY id ASC
                """
            ).fetchall()
        return [
            (self._row_to_alert(row), _deserialize_embedding(row[6]))
            for row in rows
        ]

    def remove_alert(self, user_id: int, alert_id: int) -> bool:
        """Remove an alert owned by user_id; return True if deleted, False otherwise."""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                DELETE FROM alerts
                WHERE id = ? AND user_id = ?
                """,
                (alert_id, user_id),
            )
            return cursor.rowcount > 0
