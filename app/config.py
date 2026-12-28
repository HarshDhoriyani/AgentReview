from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded exclusively from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    github_token: str = ""
    groq_api_key: str = ""
    google_api_key: str = ""
    specialist_model: str = "openai/gpt-oss-120b"
    lead_model: str = "gemini-3.1-flash-lite"
    max_diff_bytes: int = Field(default=512000, ge=1)
    max_chunks: int = Field(default=40, ge=1)
    chunk_char_budget: int = Field(default=12000, ge=500)
    concurrency: int = Field(default=1, ge=1)
    verifier_enabled: bool = False
    database_url: str = "sqlite:///reviews.db"
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""

    return Settings()
