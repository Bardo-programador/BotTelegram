"""Asynchronous pipeline worker connecting queue, cleaner, extractor, storage, and alerts."""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Protocol

from bot_telegram.alerts import PriceAlertWatcher
from bot_telegram.cleaner import clean_message_text, is_candidate_promo
from bot_telegram.embeddings import EmbeddingClientProtocol
from bot_telegram.extractor import OfferExtractor
from bot_telegram.models import ExtractedOffer, RawPromoMessage
from bot_telegram.observability import build_log_entry

logger = logging.getLogger(__name__)


class OfferStoreProtocol(Protocol):
    """Minimal persistence contract required by the pipeline worker."""

    def save_offer(
        self,
        offer: ExtractedOffer,
        embedding: list[float] | None = None,
    ) -> int | None:
        """Persist an offer and return its row ID, or None if deduplicated."""
        ...


class PromoPipelineWorker:
    """Consumes RawPromoMessage items from an async queue and runs the full deal pipeline."""

    def __init__(
        self,
        queue: asyncio.Queue[RawPromoMessage],
        extractor: OfferExtractor,
        offer_repo: OfferStoreProtocol,
        alert_watcher: PriceAlertWatcher,
        eval_samples_path: Path | None = None,
        embedder: EmbeddingClientProtocol | None = None,
        cross_group_similarity: float | None = None,
        dedup_window_hours: int | None = None,
    ) -> None:
        self.queue = queue
        self.extractor = extractor
        self.offer_repo = offer_repo
        self.alert_watcher = alert_watcher
        self.eval_samples_path = eval_samples_path
        self.embedder = embedder
        self.cross_group_similarity = cross_group_similarity
        self.dedup_window_hours = dedup_window_hours

    def _record_eval_sample(
        self,
        cleaned_text: str,
        offer: ExtractedOffer | None,
        trace_id: str,
    ) -> None:
        if self.eval_samples_path is None:
            return
        self.eval_samples_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "trace_id": trace_id,
            "raw_text": cleaned_text,
            "valid": offer is not None,
            "extracted": offer.model_dump(mode="json") if offer is not None else None,
        }
        with self.eval_samples_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    async def process_message(self, message: RawPromoMessage) -> int | None:
        """Clean, filter, extract, persist, and evaluate alerts for a single message."""
        started = time.perf_counter()
        cleaned_text = clean_message_text(message.text)

        if not is_candidate_promo(cleaned_text):
            return None

        cleaned_msg = message.model_copy(update={"text": cleaned_text})
        offer = await self.extractor.extract(cleaned_msg)
        self._record_eval_sample(cleaned_text, offer, message.trace_id)

        if offer is None:
            latency_ms = (time.perf_counter() - started) * 1000
            logger.warning(
                json.dumps(
                    build_log_entry(
                        trace_id=message.trace_id,
                        level="WARNING",
                        component="worker",
                        message="Failed to extract valid offer from candidate message",
                        latency_ms=latency_ms,
                    )
                )
            )
            return None

        embedding: list[float] | None = None
        if self.embedder is not None:
            try:
                embedding = await self.embedder.embed_text(offer.product)
            except Exception as exc:
                logger.warning(
                    json.dumps(
                        build_log_entry(
                            trace_id=message.trace_id,
                            level="WARNING",
                            component="worker",
                            message=f"Embedding generation failed, saving offer without vector: {exc}",
                            latency_ms=0.0,
                        )
                    )
                )

        save_kwargs: dict[str, object] = {}
        if embedding is not None:
            save_kwargs["embedding"] = embedding
        if self.cross_group_similarity is not None:
            save_kwargs["cross_group_similarity"] = self.cross_group_similarity
        if self.dedup_window_hours is not None:
            save_kwargs["dedup_window_hours"] = self.dedup_window_hours

        offer_id = self.offer_repo.save_offer(offer, **save_kwargs)  # type: ignore[arg-type]
        if offer_id is not None:
            if embedding is not None:
                await self.alert_watcher.evaluate_and_notify(
                    offer,
                    offer_embedding=embedding,
                )
            else:
                await self.alert_watcher.evaluate_and_notify(offer)

        latency_ms = (time.perf_counter() - started) * 1000
        logger.info(
            json.dumps(
                build_log_entry(
                    trace_id=message.trace_id,
                    level="INFO",
                    component="worker",
                    message=f"Processed offer id={offer_id}",
                    latency_ms=latency_ms,
                )
            )
        )
        return offer_id

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously consume queued messages until stop_event is set and queue drains."""
        while True:
            if stop_event is not None and stop_event.is_set() and self.queue.empty():
                break
            try:
                message = await asyncio.wait_for(self.queue.get(), timeout=0.2)
            except TimeoutError:
                continue

            try:
                await self.process_message(message)
            except Exception as exc:
                logger.exception(
                    json.dumps(
                        build_log_entry(
                            trace_id=message.trace_id,
                            level="ERROR",
                            component="worker",
                            message=f"Unhandled worker error: {exc}",
                            latency_ms=0.0,
                        )
                    )
                )
            finally:
                self.queue.task_done()
