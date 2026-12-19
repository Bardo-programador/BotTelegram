"""Application composition root running UserBot, Pipeline Worker, and Official Bot."""

import argparse
import asyncio
import json
import logging
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

from bot_telegram.adapters.llm_client import OllamaEmbeddingClient, OllamaLLMClient
from bot_telegram.adapters.telegram_bot import TelegramBotAdapter
from bot_telegram.adapters.telegram_userbot import TelethonUserBotAdapter
from bot_telegram.alerts import PriceAlertWatcher, TelegramNotifierProtocol
from bot_telegram.bot import PromoBotService
from bot_telegram.config import Settings
from bot_telegram.embeddings import EmbeddingClientProtocol
from bot_telegram.extractor import LLMClientProtocol, OfferExtractor
from bot_telegram.ingestion import PromoIngestionService
from bot_telegram.models import RawPromoMessage
from bot_telegram.query_ie import DeterministicQueryIntentParser
from bot_telegram.repository import AlertRepository, OfferRepository
from bot_telegram.worker import PromoPipelineWorker


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
        stream=sys.stdout,
    )


def _model_is_installed(target: str, installed_models: list[str]) -> bool:
    candidates = {target, f"{target}:latest"}
    return any(name in candidates for name in installed_models)


async def _warn_if_ollama_unavailable(settings: Settings) -> None:
    """Check local/remote Ollama /api/tags and print actionable diagnostics on mismatch."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.llm_base_url.rstrip('/')}/api/tags")
            resp.raise_for_status()
            installed_models = [
                m.get("name", "") for m in resp.json().get("models", [])
            ]
        for required_model in (settings.llm_model, settings.embed_model):
            if required_model and not _model_is_installed(required_model, installed_models):
                print(
                    f"⚠️  AVISO: Modelo '{required_model}' NÃO encontrado no Ollama "
                    f"({settings.llm_base_url}). Modelos visíveis: {installed_models}. "
                    f"Instale com: ollama pull {required_model}",
                    file=sys.stderr,
                )
    except Exception as exc:
        print(
            f"⚠️  AVISO: Não foi possível conectar ao Ollama em {settings.llm_base_url}: {exc}",
            file=sys.stderr,
        )


async def backfill_missing_embeddings(
    offer_repo: OfferRepository,
    embedder: EmbeddingClientProtocol,
) -> int:
    """Compute and store embeddings for any existing SQLite offers missing vectors."""
    missing = offer_repo.list_offers_missing_embeddings()
    if not missing:
        return 0
    updated = 0
    for offer_id, product_text in missing:
        try:
            vec = await embedder.embed_text(product_text)
            if vec:
                offer_repo.update_offer_embedding(offer_id, vec)
                updated += 1
        except Exception as exc:
            print(
                f"⚠️  Falha ao gerar embedding para oferta id={offer_id}: {exc}",
                file=sys.stderr,
            )
            break
    return updated


async def backfill_missing_alert_embeddings(
    alert_repo: AlertRepository,
    embedder: EmbeddingClientProtocol,
) -> int:
    """Compute and store embeddings for active SQLite alerts missing vectors."""
    missing = alert_repo.list_alerts_missing_embeddings()
    if not missing:
        return 0
    updated = 0
    for alert_id, keyword in missing:
        try:
            vec = await embedder.embed_text(keyword)
            if vec:
                alert_repo.update_alert_embedding(alert_id, vec)
                updated += 1
        except Exception as exc:
            print(
                f"⚠️  Falha ao gerar embedding para alerta id={alert_id}: {exc}",
                file=sys.stderr,
            )
            break
    return updated


async def run_list_chats(settings: Settings) -> int:
    """Authenticate UserBot interactively and print available group/channel chat IDs."""
    if not settings.telegram_api_id or not settings.telegram_api_hash.strip():
        print(
            "Erro: configure TELEGRAM_API_ID e TELEGRAM_API_HASH no arquivo .env antes de usar --list-chats.",
            file=sys.stderr,
        )
        return 1

    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue(maxsize=1)
    ingestion = PromoIngestionService(set(), queue)
    userbot = TelethonUserBotAdapter(
        api_id=settings.telegram_api_id,
        api_hash=settings.telegram_api_hash,
        session_path=settings.telegram_session,
        ingestion_service=ingestion,
    )
    chats = await userbot.list_groups_and_channels()
    print("\nGrupos e Canais encontrados na sua conta:")
    print("-" * 60)
    for chat_id, title in chats:
        print(f"{chat_id:<18} | {title}")
    print("-" * 60)
    print("Copie os IDs desejados (incluindo o sinal '-') para ALLOWED_CHAT_IDS no .env.")
    return 0


async def run_replay_failed(
    settings: Settings,
    *,
    llm_client: LLMClientProtocol | None = None,
    notifier: TelegramNotifierProtocol | None = None,
    embedder: EmbeddingClientProtocol | None = None,
) -> int:
    """Reprocess unresolved failed entries from eval_samples.jsonl into SQLite."""
    eval_path = settings.eval_samples_path
    if eval_path is None or not eval_path.is_file():
        print("Nenhum arquivo eval_samples.jsonl encontrado para reprocessar.")
        return 0

    succeeded_traces: set[str] = set()
    failed_candidates: dict[str, str] = {}

    for line in eval_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            record = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        trace_id = record.get("trace_id")
        raw_text = record.get("raw_text")
        if not isinstance(trace_id, str) or not isinstance(raw_text, str):
            continue
        if record.get("valid") is True:
            succeeded_traces.add(trace_id)
        elif record.get("valid") is False:
            failed_candidates[trace_id] = raw_text

    pending = {
        tid: text
        for tid, text in failed_candidates.items()
        if tid not in succeeded_traces
    }
    if not pending:
        print("Nenhuma amostra com falha pendente em eval_samples.jsonl.")
        return 0

    active_embedder = embedder
    if llm_client is None:
        await _warn_if_ollama_unavailable(settings)
        llm_client = OllamaLLMClient(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
        if active_embedder is None:
            active_embedder = OllamaEmbeddingClient(
                base_url=settings.llm_base_url,
                model=settings.embed_model,
            )

    offer_repo = OfferRepository(settings.db_path)
    alert_repo = AlertRepository(settings.db_path)
    offer_repo.init_db()
    alert_repo.init_db()

    extractor = OfferExtractor(llm_client=llm_client)
    active_notifier = notifier
    if active_notifier is None and settings.bot_token.strip():
        active_notifier = TelegramBotAdapter(bot_token=settings.bot_token)

    alert_watcher = (
        PriceAlertWatcher(
            alert_repo=alert_repo,
            notifier=active_notifier,
            min_similarity=settings.alert_min_similarity,
        )
        if active_notifier is not None
        else None
    )

    total = len(pending)
    saved_count = 0
    duplicate_count = 0
    still_failed = 0

    print(f"Reprocessando {total} mensagem(ns) pendente(s) de {eval_path}...")
    resolved_records: dict[str, dict[str, object]] = {}
    for idx, (trace_id, raw_text) in enumerate(pending.items(), start=1):
        try:
            chat_str, msg_str = trace_id.split(":", 1)
            chat_id, message_id = int(chat_str), int(msg_str)
        except ValueError:
            still_failed += 1
            print(f"[{idx}/{total}] ❌ trace_id inválido: {trace_id}")
            continue

        raw_msg = RawPromoMessage(
            chat_id=chat_id,
            message_id=message_id,
            text=raw_text,
            received_at=datetime.now(timezone.utc),
        )
        offer = await extractor.extract(raw_msg)
        if offer is None:
            still_failed += 1
            print(f"[{idx}/{total}] ❌ {trace_id} — falha na extração")
            continue

        vec: list[float] | None = None
        if active_embedder is not None:
            try:
                vec = await active_embedder.embed_text(offer.product)
            except Exception:
                vec = None

        row_id = offer_repo.save_offer(
            offer,
            embedding=vec,
            cross_group_similarity=settings.cross_group_dedup_similarity,
            dedup_window_hours=settings.dedup_window_hours,
        )
        resolved_records[trace_id] = {
            "trace_id": trace_id,
            "raw_text": raw_text,
            "valid": True,
            "extracted": offer.model_dump(mode="json"),
        }

        if row_id is not None:
            saved_count += 1
            print(
                f"[{idx}/{total}] ✅ {trace_id} — {offer.product} "
                f"(R$ {offer.price_cash}) salvo (id={row_id})"
            )
            if alert_watcher is not None:
                try:
                    await alert_watcher.evaluate_and_notify(offer, offer_embedding=vec)
                except Exception as exc:
                    print(
                        f"    ⚠️  Falha ao enviar alerta para {trace_id}: {exc}",
                        file=sys.stderr,
                    )
        else:
            duplicate_count += 1
            print(f"[{idx}/{total}] ⏭️  {trace_id} — já existia no banco")

    if resolved_records:
        compacted_lines: list[str] = []
        for line in eval_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                rec = json.loads(stripped)
            except json.JSONDecodeError:
                compacted_lines.append(stripped)
                continue
            tid = rec.get("trace_id")
            if isinstance(tid, str) and tid in resolved_records:
                compacted_lines.append(
                    json.dumps(resolved_records.pop(tid), ensure_ascii=False)
                )
            else:
                compacted_lines.append(stripped)
        eval_path.write_text("\n".join(compacted_lines) + "\n", encoding="utf-8")

    print(
        f"\nConcluído: {saved_count} salva(s), "
        f"{duplicate_count} já existente(s), {still_failed} falha(s) restante(s)."
    )
    return 0


async def run_app(settings: Settings, *, bot_only: bool = False) -> int:
    """Wire repositories, Ollama, Official Bot, Worker, and UserBot into one async loop."""
    if not settings.bot_token.strip():
        print(
            "Erro: configure BOT_TOKEN no arquivo .env antes de iniciar o bot.",
            file=sys.stderr,
        )
        return 1

    has_userbot_creds = bool(
        settings.telegram_api_id and settings.telegram_api_hash.strip()
    )
    if not bot_only and not has_userbot_creds:
        print(
            "Aviso: TELEGRAM_API_ID / TELEGRAM_API_HASH ausentes; iniciando apenas o Bot Oficial (--bot-only).",
            file=sys.stderr,
        )
        bot_only = True

    offer_repo = OfferRepository(settings.db_path)
    alert_repo = AlertRepository(settings.db_path)
    offer_repo.init_db()
    alert_repo.init_db()

    await _warn_if_ollama_unavailable(settings)

    llm_client = OllamaLLMClient(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
    )
    embedder = OllamaEmbeddingClient(
        base_url=settings.llm_base_url,
        model=settings.embed_model,
    )
    intent_parser = DeterministicQueryIntentParser()

    backfilled = await backfill_missing_embeddings(offer_repo, embedder)
    if backfilled:
        print(f"Embeddings gerados para {backfilled} oferta(s) existente(s) no banco.")
    backfilled_alerts = await backfill_missing_alert_embeddings(alert_repo, embedder)
    if backfilled_alerts:
        print(f"Embeddings gerados para {backfilled_alerts} alerta(s) ativo(s) no banco.")

    bot_service = PromoBotService(
        offer_repo=offer_repo,
        alert_repo=alert_repo,
        intent_parser=intent_parser,
        embedder=embedder,
        min_similarity=settings.semantic_min_similarity,
    )
    bot_adapter = TelegramBotAdapter(
        bot_token=settings.bot_token,
        bot_service=bot_service,
        allowed_user_ids=settings.allowed_user_ids,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    queue: asyncio.Queue[RawPromoMessage] = asyncio.Queue(
        maxsize=settings.queue_maxsize
    )
    extractor = OfferExtractor(llm_client=llm_client)
    alert_watcher = PriceAlertWatcher(
        alert_repo=alert_repo,
        notifier=bot_adapter,
        min_similarity=settings.alert_min_similarity,
    )
    worker = PromoPipelineWorker(
        queue=queue,
        extractor=extractor,
        offer_repo=offer_repo,
        alert_watcher=alert_watcher,
        eval_samples_path=settings.eval_samples_path,
        embedder=embedder,
        cross_group_similarity=settings.cross_group_dedup_similarity,
        dedup_window_hours=settings.dedup_window_hours,
    )

    tasks: list[asyncio.Task[None]] = [
        asyncio.create_task(bot_adapter.run_polling(stop_event), name="official_bot"),
    ]

    if not bot_only and settings.telegram_api_id is not None:
        ingestion = PromoIngestionService(settings.allowed_chat_ids, queue)
        userbot = TelethonUserBotAdapter(
            api_id=settings.telegram_api_id,
            api_hash=settings.telegram_api_hash,
            session_path=settings.telegram_session,
            ingestion_service=ingestion,
        )
        tasks.append(asyncio.create_task(worker.run(stop_event), name="pipeline_worker"))
        tasks.append(asyncio.create_task(userbot.run(stop_event), name="userbot"))

    try:
        await stop_event.wait()
    finally:
        stop_event.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bot-telegram",
        description="Telegram promotions monitor, structured deal extractor, and price alert bot",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Path to the .env configuration file (default: .env)",
    )
    parser.add_argument(
        "--list-chats",
        action="store_true",
        help="Log in via UserBot and print group/channel IDs for ALLOWED_CHAT_IDS",
    )
    parser.add_argument(
        "--replay-failed",
        action="store_true",
        help="Reprocess unresolved failed messages from eval_samples.jsonl into SQLite",
    )
    parser.add_argument(
        "--bot-only",
        action="store_true",
        help="Run only the Official Telegram Bot without starting the Telethon UserBot",
    )
    return parser


def cli(argv: list[str] | None = None) -> int:
    """CLI entrypoint for bot-telegram."""
    _configure_logging()
    args = build_arg_parser().parse_args(argv)
    settings = Settings.from_env(Path(args.env_file))

    if args.list_chats:
        return asyncio.run(run_list_chats(settings))
    if args.replay_failed:
        return asyncio.run(run_replay_failed(settings))
    return asyncio.run(run_app(settings, bot_only=args.bot_only))


if __name__ == "__main__":
    raise SystemExit(cli())
