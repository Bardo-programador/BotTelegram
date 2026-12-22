# BotTelegram — System Architecture

This document describes the reference architecture for **BotTelegram**, aligned with the diagram in `BotTelegram.drawio` and the contracts defined in `src/bot_telegram/`.

---

## 1. Overview (Hexagonal Architecture / Ports & Adapters)

The system runs as a **single asynchronous process** (`asyncio.TaskGroup`), keeping the **Core Domain** decoupled from external libraries (Telegram, HTTP/LLM, SQLite) through `Protocol` interfaces and Pydantic v2 validated models.

```text
src/bot_telegram/
├── models.py              # Pydantic v2 contracts (RawPromoMessage, ExtractedOffer, OfferSearchQuery, PriceAlert)
├── cleaner.py             # Deterministic cleaning, noise filtering, and URL normalization
├── ingestion.py           # Monitored group filtering + producer into asyncio.Queue
├── extractor.py           # LLMClientProtocol + strict ExtractedOffer validation
├── repository.py          # SQLite WAL persistence (offers + FTS5, alerts, sent_notifications)
├── alerts.py              # TelegramNotifierProtocol + PriceAlertWatcher (matching, dedup, FloodWait)
├── bot.py                 # QueryIntentParserProtocol + PromoBotService (commands + natural search)
├── observability.py       # Structured logs (trace_id, latency_ms) + secret redaction
│
├── config.py              # Typed settings (.env)
├── worker.py              # Async queue consumer (cleaner -> extractor -> repo -> alerts)
├── main.py                # Composition root running UserBot, Worker, and Official Bot
└── adapters/
    ├── telegram_userbot.py  # Telethon (MTProto) -> PromoIngestionService
    ├── telegram_bot.py      # Official Bot (@BotFather) + TelegramNotifierProtocol
    └── llm_client.py        # Async JSON Schema client (cloud API now / local Ollama later)
```

---

## 2. Responsibility: LLM vs. Core Domain

- **Core Domain (deterministic, in Python):**
  - Filtering allowed groups (`ingestion.py`).
  - Text cleaning, removal of invisible characters (`\u200b`), candidate detection, and URL normalization (`cleaner.py`).
  - Strict type and invariant validation via Pydantic (`price_cash > 0`, `http/https` URL, non-empty product) in `extractor.py`.
  - Deduplication, persistence, SQL/FTS5 search (`repository.py`), and numeric alert matching (`alerts.py`).
- **LLM Model (via `adapters/llm_client.py`):**
  - Converts **free-form promotion text → JSON** following the `ExtractedOffer` schema (`LLMClientProtocol`).
  - Converts **natural-language questions → JSON** following the `OfferSearchQuery` schema (`QueryIntentParserProtocol`).
  - Because it sits behind a `Protocol`, the provider can be swapped via configuration (cloud API initially; local Ollama on the RX 6600 when exploring local LLMs).

---

## 3. Concurrency Model (3 Tasks in `asyncio.TaskGroup`)

1. **`UserBotListener`:** Listens to events from configured groups via MTProto (Telethon), converts them to `RawPromoMessage`, and enqueues them in a bounded `asyncio.Queue` (`maxsize`) without blocking on LLM or database calls.
2. **`PromoPipelineWorker` (`worker.py`):** Consumes from the queue, runs `cleaner` → `OfferExtractor` → `OfferRepository.save_offer()` → `PriceAlertWatcher.evaluate_and_notify()`, isolating per-message exceptions and logging `trace_id` (`chat_id:message_id`).
3. **`OfficialBotRunner`:** Handles the user's private chat (protected by a `user_id` allowlist):
   - Deterministic commands (`/alerta`, `/alertas`, `/remover`) go directly to `PromoBotService` without calling the LLM.
   - Free-form questions go through `QueryIntentParserProtocol` → `OfferRepository.search_offers()`.

---

## 4. Local Persistence (`SQLite WAL` in `bot.db`)

A single SQLite database configured with `PRAGMA journal_mode=WAL;` and `PRAGMA busy_timeout=5000;` to support concurrent bot reads and worker writes:

- **`offers`**:
  - `UNIQUE(source_chat_id, source_message_id)` for event idempotency.
  - `deal_fingerprint` to avoid duplicates from reposts across different groups.
  - Virtual FTS5 table/index for fast full-text product search.
- **`alerts`**: Alert rules by `user_id`, `product_keyword`, `target_price`, and `active`.
- **`sent_notifications`**: `UNIQUE(alert_id, deal_fingerprint)` to ensure the user does not receive repeated notifications for the same offer.

---

## 5. Observability and Evaluation Dataset

- All logs go through `observability.py` (`trace_id`, `timestamp`, `level`, `component`, `latency_ms`) with redaction of `BOT_TOKEN`, `API_HASH`, `API_ID`, and `SESSION`.
- Optionally, `worker.py` can record `(raw_text, extracted_json, valid)` pairs in `eval_samples.jsonl` to build a real evaluation dataset when studying local models.
