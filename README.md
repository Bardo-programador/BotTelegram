# BotTelegram

A Telegram promotions monitor with local LLM structured extraction (Ollama), SQLite persistence (WAL + FTS5), hybrid search (lexical + semantic), and real-time price alerts.

## Features

- **UserBot ingestion (MTProto):** listens to configured groups and channels in `ALLOWED_CHAT_IDS` via Telethon without blocking on LLM or database calls.
- **Deterministic cleaning & filtering:** strips invisible characters and noise, detects candidate deal messages, and normalizes URLs before invoking the LLM.
- **Local structured extraction:** converts free-form text into Pydantic v2-validated `ExtractedOffer` objects using Ollama (`granite4.1:3b` by default) with JSON Schema structured outputs.
- **Local persistence & deduplication:** stores offers, alerts, and sent notifications in SQLite (`WAL` mode + `FTS5`), deduplicating by `(source_chat_id, source_message_id)`, `deal_fingerprint`, and cross-group semantic similarity (`CROSS_GROUP_DEDUP_SIMILARITY` / `DEDUP_WINDOW_HOURS`).
- **Hybrid search:** parses natural-language queries with deterministic information-extraction rules (`query_ie.py` — max price, store, coupon, and product) and combines SQL/FTS5 filters with vector similarity search via embeddings (`bge-m3`).
- **Price alerts:** notifies the user in private chat when a matching offer hits the target price (or for any deal when no target price is set), avoiding duplicate notifications.
- **Observability & evaluation:** emits structured logs with `trace_id` and `latency_ms` (with secret redaction) and records samples to `data/eval_samples.jsonl` for inspection and replay.

## Prerequisites

- **Python 3.13+**
- **[uv](https://docs.astral.sh/uv/)** for dependency management and execution
- **[Ollama](https://ollama.com/)** running locally (or reachable over HTTP) with the configured models:
  ```bash
  ollama pull granite4.1:3b
  ollama pull bge-m3
  ```
- **Official bot token** from [@BotFather](https://t.me/BotFather) (`BOT_TOKEN`)
- **Telegram API credentials** from [my.telegram.org](https://my.telegram.org) (`TELEGRAM_API_ID` and `TELEGRAM_API_HASH`) — optional if running with `--bot-only`

## Installation

```bash
uv sync
```

Create a `.env` file from the example:

```bash
cp .env.example .env
```

## Configuration (`.env`)

| Variable | Default | Description |
| --- | --- | --- |
| `BOT_TOKEN` | — | Official Telegram bot token from `@BotFather` (required). |
| `ALLOWED_USER_IDS` | — | Comma-separated numeric Telegram user IDs allowed to interact in private chat (send `/id` to the bot to find yours). |
| `TELEGRAM_API_ID` | — | Telegram API ID (MTProto) for reading groups/channels. |
| `TELEGRAM_API_HASH` | — | Telegram API Hash (MTProto). |
| `TELEGRAM_SESSION` | `data/userbot` | Base path for the Telethon session file. |
| `ALLOWED_CHAT_IDS` | — | Comma-separated IDs of groups/channels to monitor. |
| `LLM_PROVIDER` | `ollama` | LLM provider name. |
| `LLM_BASE_URL` | `http://127.0.0.1:11434` | Base URL for the Ollama API. |
| `LLM_MODEL` | `granite4.1:3b` | Model used for structured offer extraction. |
| `EMBED_MODEL` | `bge-m3` | Model used for semantic embeddings. |
| `SEMANTIC_MIN_SIMILARITY` | `0.56` | Minimum cosine similarity for semantic offer search. |
| `ALERT_MIN_SIMILARITY` | `0.58` | Minimum cosine similarity for triggering price alerts. |
| `CROSS_GROUP_DEDUP_SIMILARITY` | `0.80` | Minimum similarity for cross-group deduplication. |
| `DEDUP_WINDOW_HOURS` | `24` | Lookback window (hours) for cross-group deduplication. |
| `LLM_TIMEOUT_SECONDS` | `60.0` (`.env.example`) / `30.0` (code) | HTTP timeout for LLM requests in seconds. |
| `DB_PATH` | `data/bot.db` | Path to the SQLite database file. |
| `EVAL_SAMPLES_PATH` | `data/eval_samples.jsonl` | Path to the JSONL evaluation/replay log. |
| `QUEUE_MAXSIZE` | `500` | Maximum size of the internal queue between the UserBot and worker. |

## Usage

### 1. List group and channel IDs

Authenticates the UserBot interactively and prints available chat IDs for `ALLOWED_CHAT_IDS`:

```bash
uv run bot-telegram --list-chats
```

### 2. Start the full application (UserBot + Worker + Official Bot)

```bash
uv run bot-telegram
```

On startup, the app checks whether the configured Ollama models are available and automatically backfills missing embeddings for existing offers and active alerts in SQLite.

### Additional CLI options

```bash
# Run only the Official Bot (without starting the Telethon UserBot)
uv run bot-telegram --bot-only

# Reprocess unresolved failed messages from eval_samples.jsonl
uv run bot-telegram --replay-failed

# Use an alternative environment file
uv run bot-telegram --env-file path/to/.env
```

> If `TELEGRAM_API_ID` or `TELEGRAM_API_HASH` is missing, the app automatically falls back to `--bot-only` mode.

## Bot Commands (private chat)

The bot's commands and query parser are in Portuguese:

- **Free text:** searches stored offers (e.g. `Tem monitor 144hz até 900?`, `ventoinha para pc`, `ssd na kabum com cupom`).
- `/alerta <produto> [preço]` — creates a price alert with an optional max price (e.g. `/alerta nitro v15 4200` or `/alerta fone bluetooth`).
- `/alertas` — lists your active alerts.
- `/remover <id>` — removes an alert by ID (e.g. `/remover 1`).
- `/id` — displays your Telegram `user_id`.
- `/start`, `/ajuda`, `/help` — shows the help message.

## Project Structure

```text
src/bot_telegram/
├── models.py               # Pydantic v2 contracts (RawPromoMessage, ExtractedOffer, OfferSearchQuery, PriceAlert)
├── cleaner.py              # Text cleaning, noise filtering, and URL normalization
├── ingestion.py            # Allowed-chat filtering and async queue producer
├── extractor.py            # LLMClientProtocol and ExtractedOffer validation
├── embeddings.py           # EmbeddingClientProtocol and similarity helpers
├── query_ie.py             # Deterministic Portuguese search-query IE parser
├── repository.py           # SQLite WAL + FTS5 persistence (offers and alerts)
├── alerts.py               # Alert matching, deduplication, and notification
├── bot.py                  # Private-chat command routing and search service
├── observability.py        # Structured logging with secret redaction
├── config.py               # Typed settings loaded from env / .env
├── worker.py               # Async pipeline (cleaner -> extractor -> repo -> alerts)
├── main.py                 # Composition root and CLI (bot-telegram)
└── adapters/
    ├── telegram_userbot.py # Telethon (MTProto) adapter
    ├── telegram_bot.py     # Official Bot (@BotFather) adapter
    └── llm_client.py       # Async Ollama adapters (LLM and embeddings)
```

## Tests

```bash
uv run pytest
```

## Additional Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md) — detailed overview of the hexagonal architecture, concurrency model, and SQLite schema (in Portuguese).
- [BotTelegram.drawio](BotTelegram.drawio) — system architecture diagram.
- [REPORT.md](REPORT.md) — technical project report (in Portuguese).
