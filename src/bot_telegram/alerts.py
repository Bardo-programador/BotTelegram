"""Price alert evaluation and notification contracts."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Protocol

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


def matches_alert(offer: ExtractedOffer, alert: PriceAlert) -> bool:
    """Return True when an active alert's keyword and target_price match the offer."""
    if not alert.active:
        return False
    if offer.product.lower() != alert.product_keyword.lower():
        return False
    if offer.price_cash > alert.target_price:
        return False
    return True


class PriceAlertWatcher:
    """Evaluates newly persisted offers against active alerts and notifies users."""

    def __init__(
        self,
        alert_repo: AlertRepository,
        notifier: TelegramNotifierProtocol,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.alert_repo = alert_repo
        self.notifier = notifier
        self.sleep_fn = sleep_fn

    async def evaluate_and_notify(self, offer: ExtractedOffer) -> list[int]:
        """Notify owners of matching alerts, handling FloodWaitError; return notified alert IDs."""
        active_alerts = self.alert_repo.list_active_alerts()
        notified_ids: list[int] = []
        for alert in active_alerts:
            if matches_alert(offer, alert):
                try:
                    await self.notifier.send_message(
                        user_id=alert.user_id,
                        text=f"🔔 Alert: {offer.product} por {offer.price_cash} — {offer.url}",
                    )
                    notified_ids.append(alert.id)
                except FloodWaitError as e:
                    await self.sleep_fn(e.retry_after)
                    await self.notifier.send_message(
                        user_id=alert.user_id,
                        text=f"🔔 Alert: {offer.product} por {offer.price_cash} — {offer.url}",
                    )
                    notified_ids.append(alert.id)
        return notified_ids
