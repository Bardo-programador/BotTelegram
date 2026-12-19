# BotTelegram: Project Scope, Methodology, and Local LLM Benchmark Report

## 1. Project Scope and What We Have Done

### Application Scope
**BotTelegram** is a Python 3.13 Telegram deal-monitoring, structured extraction, search, and price-alert system specified in `doc.md` and `BotTelegram.drawio`. Its architecture separates asynchronous group ingestion from LLM extraction, local storage, and user-facing alerts:

* **Group Ingestion (`ingestion.py`):** A UserBot listener monitors configured Telegram promotion groups and forwards raw messages (`RawPromoMessage`) into an `asyncio.Queue` without blocking Telegram event handling.
* **Noise Filtering and Cleaning (`cleaner.py`):** Normalizes noisy whitespace and invisible characters while dropping conversational chat, stickers, and non-offer messages before calling any LLM.
* **Structured Deal Extraction (`extractor.py`):** Calls an LLM client (`LLMClientProtocol`) to parse raw promotion posts into validated `ExtractedOffer` JSON objects (product, cash price, installment price and count, coupon, store, and URL), handling malformed output or timeouts safely by returning `None`.
* **Local Persistence (`repository.py`):** Stores extracted deals (`OfferRepository`) and user rules (`AlertRepository`) in local SQLite, deduplicating offers by `(source_chat_id, source_message_id)` and supporting structured search filters (`OfferSearchQuery`).
* **Official Bot and Price Alerts (`bot.py`, `alerts.py`):** Answers private-chat search queries via intent parsing (`QueryIntentParserProtocol`), lets users create, list, and remove price alerts (`PriceAlert`), evaluates new deals deterministically against active alerts, and retries outgoing deliveries on Telegram `FloodWaitError`.
* **Observability (`observability.py`):** Produces structured log records (`trace_id`, `timestamp`, `level`, `component`, `latency_ms`, `message`) while redacting sensitive credentials (`BOT_TOKEN`, `API_HASH`, `API_ID`, `SESSION`).

### Two-Machine Hardware Split
* **Desktop (`192.168.0.104`):** AMD Ryzen 3 5300G, 16 GB RAM, AMD Radeon RX 6600 (8 GB VRAM) running Ollama `0.40.21` to host 4-bit quantized (`Q4_K_M`) 7B to 9B local models.
* **Linux Laptop:** Hosts OpenBot orchestration, architecture and TDD suite creation, and automated LAN benchmark execution against the Desktop GPU.

### Work Completed to Date
1. Configured the Python 3.13 project (`pyproject.toml`, `uv.lock`) with `pydantic`, `pytest`, and `pytest-asyncio`.
2. Implemented validated Pydantic v2 contracts in `src/bot_telegram/models.py` (11 passing schema tests), typed `NotImplementedError` stubs across all 7 pipeline modules, shared Portuguese promotion fixtures and test mocks (`FakeLLMClient`, `FakeTelegramNotifier`, `FakeQueryIntentParser`, `FakeOfferRepository`, `FakeAlertRepository`) in `tests/conftest.py`, and 42 total unit and integration tests.
3. Exposed Desktop Ollama on `0.0.0.0:11434`, installed `qwen2.5-coder:7b`, `granite3.3:8b`, and `qwen3:8b` alongside `ornith:9b`, and ran a controlled sequential benchmark across all four models.
4. Synced the highest-scoring implementation (`ornith:9b`, 34 / 42 passing tests) into `src/bot_telegram/` (preserving `models.py` and `tests/`) and committed that baseline on the `main` branch with `.gitignore`.

---

## 2. How We Have Done It

### Unattended Benchmark Pipeline
```mermaid
flowchart LR
  Pull["1. Background Pulls + Sleep Lock"] --> Prep["2. 16K Model Tag + Clean Git Sandbox"]
  Prep --> Code["3. Module Code Gen + AST Check"]
  Code --> Repair["4. Module Pytest + 1-Pass Repair"]
  Repair -->|"Next of 7 modules"| Code
  Repair -->|"All 7 done"| Score["5. Restore Tests + Full 42-Test Score"]
```

1. **Background Downloads and Sleep Guard (`pull_and_guard.sh`):** Pulled `qwen2.5-coder:7b`, `granite3.3:8b`, and `qwen3:8b` sequentially to `192.168.0.104:11434` while holding a `systemd-inhibit` lock (`sleep:idle`) so the laptop stayed awake unattended.
2. **Isolated Git-Baselined Sandboxes (`bot_telegram_eval/`):** Created four separate copies of the TDD Red starter repository (`ornith-9b`, `qwen2.5-coder-7b`, `granite3.3-8b`, `qwen3-8b`), each with a clean git commit baseline and pre-synced `.venv`, keeping the main `BotTelegram` repository untouched until scoring finished.
3. **Resolving 4K Context Truncation and Tool Bloat:** Initial agent testing with `Ornith 9B Coder` revealed two bottlenecks: Ollama's OpenAI-compatible endpoint defaulted to `context_length: 4096` tokens, while the OpenBot agent wrapper attached 86 GUI/browser MCP tool definitions (~21.5K tokens total), pushing the coding prompt out of context. We resolved both by creating zero-copy `-16k` Ollama model variants (`num_ctx: 16384`) and running a dedicated direct Python runner (`ollama_module_coder.py`) with zero MCP tool overhead.
4. **Sequential 8 GB VRAM Execution (`run_benchmark_pipeline.sh`):** Executed one model at a time on the RX 6600, explicitly unloading active models (`keep_alive: 0`) between runs so a single model plus 16K context fit comfortably in 8 GB VRAM.
5. **Module-by-Module Generation and 1-Pass Repair (`ollama_module_coder.py`):**
   * Iterated over `ingestion`, `cleaner`, `extractor`, `repository`, `alerts`, `bot`, and `observability` (up to 900 seconds per model).
   * Supplied `models.py`, `conftest.py`, the module stub, and `tests/test_<module>.py` to Ollama `/api/chat` (`num_ctx: 16384`, `num_predict: 3072`, `temperature: 0.1`, `think: false` where supported).
   * Stripped `<think>` blocks, extracted the longest syntax-valid Python block via `ast.parse`, wrote it directly to `src/bot_telegram/<module>.py`, and ran `uv run pytest` on that module's test file.
   * On failure, performed one automated repair pass using up to 2,500 characters of `pytest` output, keeping Attempt 1 if Attempt 2 regressed.
6. **Anti-Tamper Verification:** Before grading, restored `tests/` and `src/bot_telegram/models.py` from git so no model could pass by altering tests, then ran the full 42-test suite and recorded all metrics in `BENCHMARK_COMPLETE.json`.

---

## 3. Results Obtained

### Overall Model Scoreboard (42 Total Tests)

| Model | Full-Suite Score | Individual Module Sum | Duration | Git Diff Stat | Outcome |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ornith:9b` | **34 / 42** | 34 / 42 | 6m 56s (416s) | 7 files (+373 / -21) | Official winner; synced and committed to `BotTelegram` |
| `qwen2.5-coder:7b` | **31 / 42** | 31 / 42 | 6m 21s (381s) | 7 files (+259 / -21) | Fastest run; aced `cleaner.py`, failed `repository.py` |
| `qwen3:8b` | **0 / 42** (collection error) | 33 / 42 | 12m 46s (766s) | 7 files (+316 / -20) | Passed `repository.py` and `alerts.py` 100%, halted by `extractor.py` |
| `granite3.3:8b` | **0 / 42** (collection error) | 25 / 42 | 13m 31s (811s) | 6 files (+134 / -17) | Slowest run; invented missing import in `extractor.py` |

### Per-Module Pass Breakdown

| Module (Test Count) | `ornith:9b` | `qwen2.5-coder:7b` | `granite3.3:8b` | `qwen3:8b` |
| :--- | :--- | :--- | :--- | :--- |
| `models.py` (11 starter tests) | 11 / 11 | 11 / 11 | 11 / 11 | 11 / 11 |
| `ingestion.py` (3) | **3 / 3** | **3 / 3** | **3 / 3** | **3 / 3** |
| `cleaner.py` (7) | 6 / 7 | **7 / 7** | **7 / 7** | **7 / 7** |
| `extractor.py` (5) | 4 / 5 | 4 / 5 | 0 / 5 (import error) | 0 / 5 (Pydantic error) |
| `repository.py` (5) | 4 / 5 | 0 / 5 | 0 / 5 | **5 / 5** |
| `alerts.py` (4) | 1 / 4 | 1 / 4 | 1 / 4 | **4 / 4** |
| `bot.py` (4) | **4 / 4** | **4 / 4** | 2 / 4 | 2 / 4 |
| `observability.py` (3) | 1 / 3 | 1 / 3 | 1 / 3 | 1 / 3 |

### Analysis of Remaining Failures

* **`ornith:9b` (8 failing tests in the committed `BotTelegram` baseline):**
  * `alerts.py` (3 failures): `matches_alert` returned `False` for `product_keyword="nitro v15"` at `target_price=4299.00` against `sample_offer`, which also blocked `PriceAlertWatcher` notifications and `FloodWaitError` retry execution.
  * `cleaner.py` (1 failure): `clean_message_text` did not strip invisible zero-width space `\u200b`.
  * `extractor.py` (1 failure): `OfferExtractor.extract` returned `None` when JSON was wrapped inside markdown code fences.
  * `repository.py` (1 failure): `OfferRepository.search_offers` returned 2 rows instead of 1 when filtering by `coupon_keyword="GAMER"`.
  * `observability.py` (2 failures): `redact_secrets` over-redacted `"successfully"` into `"[REDACTED]"` while leaving `SESSION=1BVtsOHQBu9xSecretSessionPayload` unmasked.
* **`qwen2.5-coder:7b`:** Matched `ornith:9b` on `ingestion.py`, `extractor.py`, `bot.py`, and `observability.py`, beat it on `cleaner.py` (7 / 7), and failed all 5 `repository.py` tests due to a missing `_connect` method on `OfferRepository` and an invalid `row_factory` keyword in `sqlite3.connect`.
* **`qwen3:8b`:** Achieved the only 100% pass scores on `repository.py` (5 / 5) and `alerts.py` (4 / 4), plus 7 / 7 on `cleaner.py`, but broke full-suite collection by using deprecated Pydantic v1 `@validator("*", check_if_empty=False)` syntax in `extractor.py`.
* **`granite3.3:8b`:** Passed `ingestion.py` and `cleaner.py` cleanly, but failed collection in `extractor.py` by importing a non-existent `.llm_client` module.

### Practical Conclusions
1. **Cross-model strengths:** Five of the seven implementation modules already have a 100% passing local solution across the tested models (`ingestion.py`, `cleaner.py`, `repository.py`, `alerts.py`, and `bot.py`). Combining `ornith:9b` (`ingestion.py`, `bot.py`) with `qwen3:8b` (`cleaner.py`, `repository.py`, `alerts.py`) reaches **39 / 42** passing tests before addressing the two remaining edge cases in `extractor.py` and `observability.py`.
2. **Use cases where small local LLMs (7B to 9B on an 8 GB RX 6600) are good:**
   * **Structured JSON extraction and user-intent parsing:** Turning messy promotion posts (`extractor.py`) or natural search questions (`bot.py`) into typed fields when paired with deterministic IE rules (`cleaner.py`) and strict Pydantic validation.
   * **Privacy-sensitive and offline analysis:** Scanning logs containing tokens or session strings, private chat histories, and local documents that should never leave your machine.
   * **High-volume 24/7 background tasks at zero API cost:** Filtering group noise, classifying messages, and summarizing local feeds continuously without cloud rate limits or per-token billing.
   * **Synthetic test mocks and fixture generation:** Creating realistic sample deals, edge-case inputs, and prompt validation datasets aligned with the production schema.
   * **Focused single-file coding, small utilities, and autocomplete:** Implementing well-scoped functions or small modules when given a 16K context window, clear tests, and minimal tool overhead.
3. **Where larger models still lead:** Multi-file architecture design, complex cross-module debugging, and long agent loops carrying dozens of MCP tool definitions remain better suited to larger subscription or cloud models.
