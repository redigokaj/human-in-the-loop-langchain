"""Settings, read from the environment and `.env`.

Local dev (`uv run hitl`) uses SQLite for the app data, the knowledge-base vectors
(sqlite-vector) and the LangGraph checkpointer. Docker Compose sets `DATABASE_URL`
to Postgres, which then holds all of them (vectors via pgvector).
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]

Provider = Literal["groq", "anthropic", "openai"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- LLM -------------------------------------------------------------
    llm_provider: Provider = "groq"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-5-5"
    openai_api_key: str = ""
    openai_model: str = "gpt-5-mini"
    llm_temperature: float = 0.0

    # --- Storage ---------------------------------------------------------
    # SQLite locally, Postgres in Docker (postgresql+psycopg://user:pw@host/db).
    database_url: str = f"sqlite:///{ROOT_DIR / 'data' / 'app.db'}"
    # Only used when database_url is SQLite: the checkpointer gets its own file.
    checkpoint_sqlite_path: str = str(ROOT_DIR / "data" / "checkpoints.db")

    # Knowledge base: vectors live in the app database (pgvector or sqlite-vector).
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_cache_dir: str = str(ROOT_DIR / "data" / "models")
    knowledge_dir: str = str(ROOT_DIR / "data" / "knowledge")

    # --- Human in the loop policy ---------------------------------------
    # chance of a mistake x cost of the mistake > cost of one review
    # 2% x EUR 50 = EUR 1 = two minutes of a EUR 30/hour reviewer.
    review_above_eur: float = 50.0
    # Silence must never count as approval: pending requests older than this
    # are rejected by a background job.
    approval_timeout_minutes: float = 24 * 60
    expiry_check_seconds: float = 60.0

    # Failed name checks allowed per conversation before order lookups are locked.
    max_failed_verifications: int = 3

    # --- Logging ---------------------------------------------------------
    log_level: str = "INFO"
    log_format: Literal["json", "text"] = "json"  # console format; files are always JSON
    log_dir: str = str(ROOT_DIR / "logs")  # empty = stdout only
    log_max_bytes: int = 20 * 1024 * 1024
    log_backup_count: int = 10
    # Customer messages and model replies may contain personal data: switch off
    # (lengths only) where your retention policy requires it.
    log_llm_content: bool = True
    log_max_content_chars: int = 4000

    # --- Persona / API ---------------------------------------------------
    company_name: str = "Brightwave Home"
    assistant_name: str = "Mila"
    api_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    frontend_dist: str = str(ROOT_DIR / "frontend" / "dist")
    seed_on_startup: bool = True

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgres")

    @property
    def postgres_dsn(self) -> str:
        """The plain libpq DSN the LangGraph Postgres checkpointer expects."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)

    def api_key_for(self, provider: Provider) -> str:
        return {
            "groq": self.groq_api_key,
            "anthropic": self.anthropic_api_key,
            "openai": self.openai_api_key,
        }[provider]

    def model_for(self, provider: Provider) -> str:
        return {
            "groq": self.groq_model,
            "anthropic": self.anthropic_model,
            "openai": self.openai_model,
        }[provider]

    def available_providers(self) -> list[Provider]:
        return [p for p in ("groq", "anthropic", "openai") if self.api_key_for(p)]


@dataclass(frozen=True)
class Reviewer:
    """Who may decide, and up to which amount (None = no limit).

    The middleware checks the *shape* of a decision, not the person.
    The API checks the person against this table.
    """

    id: str
    name: str
    role: str
    limit_eur: float | None


REVIEWERS: dict[str, Reviewer] = {
    r.id: r
    for r in (
        Reviewer("sam", "Sam Ortiz", "Support agent", 200.0),
        Reviewer("lee", "Lee Novak", "Team lead", 1000.0),
        Reviewer("fin", "Farah Idris", "Finance", None),
    )
}


@lru_cache
def get_settings() -> Settings:
    return Settings()
