"""Integration tests for the async PromoPipelineWorker and Settings."""

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from bot_telegram.alerts import PriceAlertWatcher
from bot_telegram.config import Settings
from bot_telegram.extractor import OfferExtractor
from bot_telegram.ingestion import PromoIngestionService
from bot_telegram.main import run_replay_failed
from bot_telegram.models import OfferSearchQuery, PriceAlert, RawPromoMessage
from bot_telegram.repository import AlertRepository, OfferRepository
from bot_telegram.worker import PromoPipelineWorker
from tests.conftest import FakeLLMClient, FakeTelegramNotifier


async def test_worker_processes_candidate_offer_saves_and_notifies(
    sqlite_db_path: Path,
    tmp_path: Path,
    promo_notebook_msg: RawPromoMessage,
) -> None:
    """Ingest, clean, extract, persist, notify alert, and record eval sample."""
    offer_repo = OfferRepository(sqlite_db_path)
    alert_repo = AlertRepository(sqlite_db_path)
    offer_repo.init_db()
    alert_repo.init_db()
    alert_repo.create_alert(
        PriceAlert(user_id=101, product_keyword="nitro v15", target_price=Decimal("4500.00"))
    )

    payload = json.dumps(
        {
            "product": "Notebook Gamer Acer Nitro V15 RTX 3050",
            "price_cash": "4299.00",
            "coupon": "GAMER200",
            "store": "Kabum",
            "url": "https://example.com/ofertas/nitro-v15",
        }
    )
    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue(maxsize=10)
    ingestion = PromoIngestionService({promo_notebook_msg.chat_id}, queue)
    notifier = FakeTelegramNotifier()
    eval_path = tmp_path / "eval_samples.jsonl"

    worker = PromoPipelineWorker(
        queue=queue,
        extractor=OfferExtractor(FakeLLMClient(payload)),
        offer_repo=offer_repo,
        alert_watcher=PriceAlertWatcher(alert_repo=alert_repo, notifier=notifier),
        eval_samples_path=eval_path,
    )

    assert await ingestion.handle_incoming_message(promo_notebook_msg) is True
    stop_event = asyncio.Event()
    stop_event.set()
    await worker.run(stop_event=stop_event)

    assert len(notifier.sent_messages) == 1
    assert notifier.sent_messages[0][0] == 101
    assert eval_path.is_file()
    sample_line = json.loads(eval_path.read_text(encoding="utf-8").strip())
    assert sample_line["valid"] is True
    assert sample_line["trace_id"] == promo_notebook_msg.trace_id


async def test_worker_skips_noise_without_calling_llm(
    sqlite_db_path: Path,
) -> None:
    """Drop casual chat messages in cleaner before invoking the LLM."""
    offer_repo = OfferRepository(sqlite_db_path)
    alert_repo = AlertRepository(sqlite_db_path)
    offer_repo.init_db()
    alert_repo.init_db()

    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue(maxsize=10)
    notifier = FakeTelegramNotifier()
    worker = PromoPipelineWorker(
        queue=queue,
        extractor=OfferExtractor(FakeLLMClient(RuntimeError("LLM should not be called"))),
        offer_repo=offer_repo,
        alert_watcher=PriceAlertWatcher(alert_repo=alert_repo, notifier=notifier),
    )

    noise_msg = RawPromoMessage(
        chat_id=-100111222333,
        message_id=999,
        text="Bom dia pessoal, tudo bem?",
        received_at=datetime.now(timezone.utc),
    )
    result = await worker.process_message(noise_msg)

    assert result is None
    assert notifier.sent_messages == []


def test_settings_from_env_file_parses_values(tmp_path: Path) -> None:
    """Load typed settings from a .env file."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "TELEGRAM_API_ID=12345\n"
        "ALLOWED_CHAT_IDS=-100111,-100222\n"
        "ALLOWED_USER_IDS=777\n"
        "LLM_PROVIDER=gemini\n"
        "LLM_MODEL=gemini-2.5-flash\n"
        "DB_PATH=custom/bot.db\n",
        encoding="utf-8",
    )

    settings = Settings.from_env(env_file)

    assert settings.telegram_api_id == 12345
    assert settings.allowed_chat_ids == {-100111, -100222}
    assert settings.allowed_user_ids == {777}
    assert settings.llm_provider == "gemini"
    assert settings.llm_model == "gemini-2.5-flash"
    assert settings.db_path == Path("custom/bot.db")


async def test_replay_failed_recovers_entries_and_is_idempotent(
    sqlite_db_path: Path,
    tmp_path: Path,
) -> None:
    """Reprocess valid=False samples into SQLite once and skip them on subsequent runs."""
    eval_path = tmp_path / "eval_samples.jsonl"
    failed_sample = {
        "trace_id": "-1003798721029:180411",
        "raw_text": "Fechadura Eletrônica Silvana R$ 180,00 https://meli.la/1cRVfBg",
        "valid": False,
        "extracted": None,
    }
    eval_path.write_text(json.dumps(failed_sample) + "\n", encoding="utf-8")

    alert_repo = AlertRepository(sqlite_db_path)
    alert_repo.init_db()
    alert_repo.create_alert(
        PriceAlert(user_id=777, product_keyword="Fechadura", target_price=Decimal("200.00"))
    )

    settings = Settings(db_path=sqlite_db_path, eval_samples_path=eval_path)
    llm_payload = json.dumps(
        {
            "product": "Fechadura Eletrônica Silvana Smart Lock",
            "price_cash": "180.00",
            "url": "https://meli.la/1cRVfBg",
        }
    )
    fake_llm = FakeLLMClient(llm_payload)
    notifier = FakeTelegramNotifier()

    exit_code = await run_replay_failed(settings, llm_client=fake_llm, notifier=notifier)
    assert exit_code == 0

    offer_repo = OfferRepository(sqlite_db_path)
    stored = offer_repo.search_offers(OfferSearchQuery(product_keyword="Fechadura"))
    assert len(stored) == 1
    assert stored[0].source_chat_id == -1003798721029
    assert stored[0].source_message_id == 180411
    assert len(notifier.sent_messages) == 1

    # Second run must see the appended valid=True record and skip calling the LLM
    failing_llm = FakeLLMClient(RuntimeError("Should not be called when nothing pending"))
    second_code = await run_replay_failed(settings, llm_client=failing_llm, notifier=notifier)
    assert second_code == 0
    assert len(notifier.sent_messages) == 1

