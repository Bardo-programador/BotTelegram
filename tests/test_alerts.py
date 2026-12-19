"""Tests for price alert matching and FloodWait-resilient notifications."""

from decimal import Decimal

from bot_telegram.alerts import PriceAlertWatcher, matches_alert
from bot_telegram.models import ExtractedOffer, PriceAlert
from tests.conftest import FakeAlertRepository, FakeTelegramNotifier


def test_matches_alert_true_when_keyword_and_target_price_satisfied(
    sample_offer: ExtractedOffer,
) -> None:
    """Match case-insensitively when offer cash price is at or below target_price."""
    alert = PriceAlert(
        id=1,
        user_id=101,
        product_keyword="nitro v15",
        target_price=Decimal("4299.00"),
        active=True,
    )

    assert matches_alert(sample_offer, alert) is True


def test_matches_alert_false_when_expensive_mismatched_or_inactive(
    sample_offer: ExtractedOffer,
) -> None:
    """Reject alerts whose price is above target, keyword differs, or active=False."""
    too_expensive = PriceAlert(
        id=2,
        user_id=101,
        product_keyword="Nitro V15",
        target_price=Decimal("3999.00"),
        active=True,
    )
    wrong_product = PriceAlert(
        id=3,
        user_id=101,
        product_keyword="MacBook",
        target_price=Decimal("9000.00"),
        active=True,
    )
    inactive_alert = PriceAlert(
        id=4,
        user_id=101,
        product_keyword="Nitro V15",
        target_price=Decimal("5000.00"),
        active=False,
    )

    assert matches_alert(sample_offer, too_expensive) is False
    assert matches_alert(sample_offer, wrong_product) is False
    assert matches_alert(sample_offer, inactive_alert) is False


async def test_alert_watcher_notifies_matching_users(
    sample_offer: ExtractedOffer,
    sample_alert: PriceAlert,
) -> None:
    """Send notifications for active matching alerts and return their IDs."""
    non_matching = PriceAlert(
        id=2,
        user_id=202,
        product_keyword="PlayStation 5",
        target_price=Decimal("3500.00"),
        active=True,
    )
    alert_repo = FakeAlertRepository([sample_alert, non_matching])
    notifier = FakeTelegramNotifier()
    watcher = PriceAlertWatcher(alert_repo=alert_repo, notifier=notifier)  # type: ignore[arg-type]

    notified_ids = await watcher.evaluate_and_notify(sample_offer)

    assert notified_ids == [sample_alert.id]
    assert len(notifier.sent_messages) == 1
    sent_user_id, sent_text = notifier.sent_messages[0]
    assert sent_user_id == sample_alert.user_id
    assert sample_offer.url in sent_text


async def test_alert_watcher_handles_flood_wait_and_retries(
    sample_offer: ExtractedOffer,
    sample_alert: PriceAlert,
) -> None:
    """Wait for FloodWaitError.retry_after using sleep_fn and retry delivery once."""
    alert_repo = FakeAlertRepository([sample_alert])
    notifier = FakeTelegramNotifier(flood_wait_seconds_once=1.5)
    sleep_calls: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleep_calls.append(seconds)

    watcher = PriceAlertWatcher(
        alert_repo=alert_repo,  # type: ignore[arg-type]
        notifier=notifier,
        sleep_fn=fake_sleep,
    )

    notified_ids = await watcher.evaluate_and_notify(sample_offer)

    assert sleep_calls == [1.5]
    assert notifier.attempts == 2
    assert notified_ids == [sample_alert.id]
    assert len(notifier.sent_messages) == 1


def test_matches_alert_without_target_price_matches_any_offer_price(
    sample_offer: ExtractedOffer,
) -> None:
    """Match any price when PriceAlert.target_price is None."""
    any_price_alert = PriceAlert(
        id=10,
        user_id=101,
        product_keyword="nitro v15",
        target_price=None,
        active=True,
    )

    assert matches_alert(sample_offer, any_price_alert) is True

