"""Application configuration loaded from environment variables.

Never exposes secrets to LLMs or logs.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_mode: Literal["demo", "live"] = Field(default="live")
    app_env: str = Field(default="development")
    default_timezone: str = Field(default="Asia/Kolkata")
    app_secret_key: str = Field(default="vero-poc-dev-only-secret-change-in-production")

    database_path: str = Field(default="./data/vero_poc.db")

    api_base_url: str = Field(default="http://localhost:8000")
    streamlit_url: str = Field(default="http://localhost:8501")

    # Google OAuth 2.0
    google_client_id: str = Field(default="")
    google_client_secret: str = Field(default="")
    google_redirect_uri: str = Field(default="http://localhost:8000/auth/google/callback")
    google_calendar_mcp_url: str = Field(
        default="https://calendarmcp.googleapis.com/mcp/v1"
    )
    google_oauth_scopes: str = Field(
        default=(
            "https://www.googleapis.com/auth/calendar.events "
            "https://www.googleapis.com/auth/calendar.readonly"
        )
    )

    # LLM settings (accepts GEMINI_API_KEY case-insensitively, e.g. Gemini_API_KEY)
    gemini_api_key: str = Field(default="")
    gemini_model: str = Field(default="gemini-3.8-flash")

    # Reliability & Quotas
    mcp_request_timeout_seconds: float = Field(default=20.0)
    mcp_max_retries: int = Field(default=3)
    mcp_daily_quota_limit: int = Field(default=5000)

    @property
    def resolved_db_path(self) -> Path:
        path = Path(self.database_path)
        if not path.is_absolute():
            path = Path.cwd() / path
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def oauth_scopes_list(self) -> list[str]:
        return [s.strip() for s in self.google_oauth_scopes.split() if s.strip()]

    @property
    def is_live_oauth_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def is_llm_configured(self) -> bool:
        return bool(self.gemini_api_key)

    def safe_public_status(self) -> dict[str, object]:
        """Return non-sensitive runtime status safe for UI and API responses."""
        return {
            "app_mode": self.app_mode,
            "default_timezone": self.default_timezone,
            "google_calendar_mcp_url": self.google_calendar_mcp_url,
            "oauth_configured": self.is_live_oauth_configured,
            "llm_configured": self.is_llm_configured,
            "llm_model": self.gemini_model,
            "daily_quota_limit": self.mcp_daily_quota_limit,
            "oauth_scopes": self.oauth_scopes_list,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings accessor."""
    return Settings()
