"""Environment-driven application configuration."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed settings loaded from environment variables (and optional .env)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    openrouter_api_key: str = ""
    llm_chain: str = (
        "gemini:gemini-3.5-flash-lite,"
        "gemini:gemini-3.1-flash-lite,"
        "groq:openai/gpt-oss-120b,"
        "groq:qwen/qwen3.8-27b,"
        "openrouter:openai/gpt-4o-mini:free"
    )
    app_base_url: str = "http://localhost:8000"
    enforce_open_hours: bool = False
    sim_speed: float = 1.0
    confirmation_ttl_seconds: int = 300

    @property
    def normalized_database_url(self) -> str:
        """Ensure SQLAlchemy uses the psycopg v3 driver."""
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+psycopg://", 1)
        if url.startswith("postgresql://") and "+psycopg" not in url:
            return url.replace("postgresql://", "postgresql+psycopg://", 1)
        return url


@lru_cache
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
