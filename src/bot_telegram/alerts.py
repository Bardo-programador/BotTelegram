"""Price alert evaluation and notification contracts."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

from bot_telegram.embeddings import hybrid_similarity_score
from bot_telegram.models import ExtractedOffer, PriceAlert
from bot_telegram.repository import AlertRepository


class FloodWaitError(Exception):
    """Raised when Telegram rate-limits outgoing bot messages."""

    def __init__(self, retry_after: float, message: str = "Flood wait required") -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TelegramNotifierProtocol(Protocol):
    """Protocol for sending private notifications via the official Telegram bot."""

    async def send_message(self, user_id: int, text: str) -> None:
        """Deliver a notification text message to user_id."""
        ...


def matches_alert(
    offer: ExtractedOffer,
    alert: PriceAlert,
    *,
    offer_embedding: list[float] | None = None,
    alert_embedding: list[float] | None = None,
    min_similarity: float = 0.58,
) -> bool:
    """Return True when an active alert matches by exact keyword or semantic similarity."""
    if not alert.active:
        return False
    if alert.target_price is not None and offer.price_cash > alert.target_price:
        return False

    keyword = alert.product_keyword.strip().lower()
    if not keyword:
        return False
    if keyword in offer.product.lower():
        return True

    if offer_embedding is not None and alert_embedding is not None:
        score = hybrid_similarity_score(
            query_text=keyword,
            product_text=offer.product,
            query_embedding=alert_embedding,
            product_embedding=offer_embedding,
        )
        return score >= min_similarity

    return False


class PriceAlertWatcher:
    """Evaluates newly persisted offers against active alerts and notifies users."""

    def __init__(
        self,
        alert_repo: AlertRepository,
        notifier: TelegramNotifierProtocol,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        min_similarity: float = 0.58,
    ) -> None:
        self.alert_repo = alert_repo
        self.notifier = notifier
        self.sleep_fn = sleep_fn
        self.min_similarity = min_similarity

    async def evaluate_and_notify(
        self,
        offer: ExtractedOffer,
        *,
        offer_embedding: list[float] | None = None,
    ) -> list[int]:
        """Notify owners of matching alerts, handling FloodWaitError; return notified alert IDs."""
        if hasattr(self.alert_repo, "list_active_alerts_with_embeddings"):
            alerts_with_vecs = self.alert_repo.list_active_alerts_with_embeddings()
        else:
            alerts_with_vecs = [
                (alert, None) for alert in self.alert_repo.list_active_alerts()
            ]

        notified_ids: list[int] = []
        notification_text = (
            f"🔔 Alerta: {offer.product} por R$ {offer.price_cash} — {offer.url}"
        )

        for alert, alert_vec in alerts_with_vecs:
            if alert.id is None or not matches_alert(
                offer,
                alert,
                offer_embedding=offer_embedding,
                alert_embedding=alert_vec,
                min_similarity=self.min_similarity,
            ):
                continue
            try:
                await self.notifier.send_message(
                    user_id=alert.user_id,
                    text=notification_text,
                )
            except FloodWaitError as exc:
                await self.sleep_fn(exc.retry_after)
                await self.notifier.send_message(
                    user_id=alert.user_id,
                    text=notification_text,
                )
            notified_ids.append(alert.id)
        return notified_ids
