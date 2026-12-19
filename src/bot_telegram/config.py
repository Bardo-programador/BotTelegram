"""Typed application configuration loaded from environment variables or a .env file."""

import os
from pathlib import Path

from pydantic import BaseModel, Field


def _parse_int_set(raw: str) -> set[int]:
    if not raw.strip():
        return set()
    return {int(item.strip()) for item in raw.split(",") if item.strip()}


def _load_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


class Settings(BaseModel):
    """Runtime settings for BotTelegram."""

    telegram_api_id: int | None = None
    telegram_api_hash: str = ""
    telegram_session: str = "data/userbot"
    bot_token: str = ""
    allowed_chat_ids: set[int] = Field(default_factory=set)
    allowed_user_ids: set[int] = Field(default_factory=set)

    llm_provider: str = "ollama"
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "granite4.1:3b"
    embed_model: str = "bge-m3"
    semantic_min_similarity: float = Field(default=0.56, ge=0.0, le=1.0)
    alert_min_similarity: float = Field(default=0.58, ge=0.0, le=1.0)
    cross_group_dedup_similarity: float = Field(default=0.80, ge=0.0, le=1.0)
    dedup_window_hours: int = Field(default=24, ge=0)
    llm_api_key: str = ""
    llm_timeout_seconds: float = Field(default=30.0, gt=0)

    db_path: Path = Path("data/bot.db")
    eval_samples_path: Path | None = Path("data/eval_samples.jsonl")
    queue_maxsize: int = Field(default=500, ge=1)

    @classmethod
    def from_env(cls, env_file: str | Path | None = ".env") -> "Settings":
        """Build Settings from process environment variables with optional .env fallback."""
        file_vars = _load_dotenv(Path(env_file)) if env_file is not None else {}

        def get(key: str, default: str = "") -> str:
            return os.environ.get(key, file_vars.get(key, default))

        api_id_raw = get("TELEGRAM_API_ID")
        eval_raw = get("EVAL_SAMPLES_PATH", "data/eval_samples.jsonl")

        return cls(
            telegram_api_id=int(api_id_raw) if api_id_raw else None,
            telegram_api_hash=get("TELEGRAM_API_HASH"),
            telegram_session=get("TELEGRAM_SESSION", "data/userbot"),
            bot_token=get("BOT_TOKEN"),
            allowed_chat_ids=_parse_int_set(get("ALLOWED_CHAT_IDS")),
            allowed_user_ids=_parse_int_set(get("ALLOWED_USER_IDS")),
            llm_provider=get("LLM_PROVIDER", "ollama"),
            llm_base_url=get("LLM_BASE_URL", "http://127.0.0.1:11434"),
            llm_model=get("LLM_MODEL", "granite4.1:3b"),
            embed_model=get("EMBED_MODEL", "bge-m3"),
            semantic_min_similarity=float(get("SEMANTIC_MIN_SIMILARITY", "0.56")),
            alert_min_similarity=float(get("ALERT_MIN_SIMILARITY", "0.58")),
            cross_group_dedup_similarity=float(
                get("CROSS_GROUP_DEDUP_SIMILARITY", "0.80")
            ),
            dedup_window_hours=int(get("DEDUP_WINDOW_HOURS", "24")),
            llm_api_key=get("LLM_API_KEY"),
            llm_timeout_seconds=float(get("LLM_TIMEOUT_SECONDS", "30.0")),
            db_path=Path(get("DB_PATH", "data/bot.db")),
            eval_samples_path=Path(eval_raw) if eval_raw else None,
            queue_maxsize=int(get("QUEUE_MAXSIZE", "500")),
        )
