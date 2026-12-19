# BotTelegram — Arquitetura do Sistema

Este documento descreve a arquitetura de referência para o desenvolvimento real do **BotTelegram**, alinhada ao diagrama em `BotTelegram.drawio` e aos contratos já definidos em `src/bot_telegram/`.

---

## 1. Visão Geral (Arquitetura Hexagonal / Ports & Adapters)

O sistema roda como um **processo único assíncrono** (`asyncio.TaskGroup`), mantendo o **Core Domain** desacoplado de bibliotecas externas (Telegram, HTTP/LLM, SQLite) por meio de `Protocol`s e modelos validados em Pydantic v2.

```text
src/bot_telegram/
├── models.py              # Contratos Pydantic v2 (RawPromoMessage, ExtractedOffer, OfferSearchQuery, PriceAlert)
├── cleaner.py             # Limpeza determinística, filtro de ruído e normalização de URL
├── ingestion.py           # Filtro de grupos monitorados + produtor na asyncio.Queue
├── extractor.py           # LLMClientProtocol + validação estrita de ExtractedOffer
├── repository.py          # Persistência SQLite WAL (offers + FTS5, alerts, sent_notifications)
├── alerts.py              # TelegramNotifierProtocol + PriceAlertWatcher (match, dedup, FloodWait)
├── bot.py                 # QueryIntentParserProtocol + PromoBotService (comandos + busca natural)
├── observability.py       # Logs estruturados (trace_id, latency_ms) + redação de segredos
│
├── config.py              # Settings tipadas (.env)
├── worker.py              # Consumidor assíncrono da fila (cleaner -> extractor -> repo -> alerts)
├── main.py                # Composition root executando UserBot, Worker e Official Bot
└── adapters/
    ├── telegram_userbot.py  # Telethon (MTProto) -> PromoIngestionService
    ├── telegram_bot.py      # Bot oficial (@BotFather) + TelegramNotifierProtocol
    └── llm_client.py        # Cliente async com JSON Schema (Cloud API agora / Ollama local depois)
```

---

## 2. Responsabilidade: LLM vs. Core Domain

- **Core Domain (determinístico, em Python):**
  - Filtragem de grupos permitidos (`ingestion.py`).
  - Limpeza de texto, remoção de caracteres invisíveis (`\u200b`), detecção de candidatos e normalização de URLs (`cleaner.py`).
  - Validação estrita de tipos e invariantes via Pydantic (`price_cash > 0`, URL `http/https`, produto não vazio) em `extractor.py`.
  - Deduplicação, persistência, busca SQL/FTS5 (`repository.py`) e comparação numérica de alertas (`alerts.py`).
- **Modelo LLM (via `adapters/llm_client.py`):**
  - Converte **texto livre de promoção → JSON** seguindo o schema de `ExtractedOffer` (`LLMClientProtocol`).
  - Converte **perguntas em linguagem natural → JSON** seguindo o schema de `OfferSearchQuery` (`QueryIntentParserProtocol`).
  - Por ficar atrás de `Protocol`, o provedor pode ser trocado via configuração (API em nuvem no início; Ollama local na RX 6600 quando for estudar LLMs locais).

---

## 3. Modelo de Concorrência (3 Tasks em `asyncio.TaskGroup`)

1. **`UserBotListener`:** Escuta eventos dos grupos configurados via MTProto (Telethon), converte em `RawPromoMessage` e enfileira em uma `asyncio.Queue` limitada (`maxsize`), sem bloquear em chamadas de LLM ou banco.
2. **`PromoPipelineWorker` (`worker.py`):** Consome da fila, executa `cleaner` → `OfferExtractor` → `OfferRepository.save_offer()` → `PriceAlertWatcher.evaluate_and_notify()`, isolando exceções por mensagem e registrando `trace_id` (`chat_id:message_id`).
3. **`OfficialBotRunner`:** Atende o chat privado do usuário (protegido por allowlist de `user_id`):
   - Comandos determinísticos (`/alerta`, `/alertas`, `/remover`) vão direto ao `PromoBotService` sem chamar LLM.
   - Perguntas livres passam por `QueryIntentParserProtocol` → `OfferRepository.search_offers()`.

---

## 4. Persistência Local (`SQLite WAL` em `bot.db`)

Uma única base SQLite configurada com `PRAGMA journal_mode=WAL;` e `PRAGMA busy_timeout=5000;` para suportar leituras do bot e escritas do worker simultaneamente:

- **`offers`**:
  - `UNIQUE(source_chat_id, source_message_id)` para idempotência de eventos.
  - `deal_fingerprint` para evitar duplicatas de repostagens entre grupos diferentes.
  - Índice/tabela virtual FTS5 para busca textual rápida por produto.
- **`alerts`**: Regras de alerta por `user_id`, `product_keyword`, `target_price` e `active`.
- **`sent_notifications`**: `UNIQUE(alert_id, deal_fingerprint)` para garantir que o usuário não receba notificações repetidas para a mesma oferta.

---

## 5. Observabilidade e Dataset de Estudo

- Todos os logs passam por `observability.py` (`trace_id`, `timestamp`, `level`, `component`, `latency_ms`) com redação de `BOT_TOKEN`, `API_HASH`, `API_ID` e `SESSION`.
- Opcionalmente, `worker.py` pode gravar pares `(raw_text, extracted_json, valid)` em `eval_samples.jsonl` para montar um dataset real de avaliações quando iniciar os estudos com modelos locais.
