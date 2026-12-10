"""Runtime settings loaded exclusively from environment variables."""

from __future__ import annotations

import base64
import os
import secrets
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_SQLITE_URL = "sqlite:///./aushadhipulse_dev.sqlite3"


def _first_env(*names: str) -> str:
    """Return the first non-empty stripped environment variable from names."""
    for name in names:
        if val := os.environ.get(name, "").strip():
            return val
    return ""


def _ephemeral_hex() -> str:
    return secrets.token_hex(32)


def _ephemeral_ed25519_seed_b64() -> str:
    return base64.b64encode(secrets.token_bytes(32)).decode("ascii")


class Settings(BaseSettings):
    """Application runtime configuration."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: str = Field(default="development", alias="ENVIRONMENT")
    database_url: str = Field(default="sqlite:///./aushadhipulse_dev.sqlite3", alias="DATABASE_URL")
    direct_database_url: str = Field(default="", alias="DIRECT_DATABASE_URL")

    jwt_secret_key: str = Field(default_factory=_ephemeral_hex, alias="JWT_SECRET_KEY")
    jwt_access_ttl_minutes: int = Field(default=15, alias="JWT_ACCESS_TTL_MINUTES")
    refresh_token_ttl_days: int = Field(default=7, alias="REFRESH_TOKEN_TTL_DAYS")
    csrf_secret: str = Field(default_factory=_ephemeral_hex, alias="CSRF_SECRET")
    audit_ed25519_private_key_b64: str = Field(
        default_factory=_ephemeral_ed25519_seed_b64,
        alias="AUDIT_ED25519_PRIVATE_KEY_B64",
    )
    cron_secret: str = Field(default_factory=_ephemeral_hex, alias="CRON_SECRET")
    cors_allowed_origins: str = Field(
        default="http://localhost:5173", alias="CORS_ALLOWED_ORIGINS"
    )
    cookie_secure: bool = Field(default=False, alias="COOKIE_SECURE")
    llm_narrator_enabled: bool = Field(default=False, alias="LLM_NARRATOR_ENABLED")
    llm_api_key: str = Field(default="", alias="LLM_API_KEY")

    @model_validator(mode="after")
    def validate_production_secrets(self) -> Settings:
        """Apply Vercel Postgres/Supabase env fallbacks and fail fast if prod secrets missing."""
        if self.database_url == _DEFAULT_SQLITE_URL and (
            alt_url := _first_env("POSTGRES_URL", "POSTGRES_PRISMA_URL", "STORAGE_POSTGRES_URL")
        ):
            self.database_url = alt_url
        if not self.direct_database_url:
            self.direct_database_url = _first_env(
                "POSTGRES_URL_NON_POOLING", "STORAGE_POSTGRES_URL_NON_POOLING"
            )

        if self.environment == "production":
            for name, val in [
                ("DATABASE_URL", self.database_url),
                ("JWT_SECRET_KEY", self.jwt_secret_key),
                ("AUDIT_ED25519_PRIVATE_KEY_B64", self.audit_ed25519_private_key_b64),
                ("CRON_SECRET", self.cron_secret),
            ]:
                if not val or "CHANGE_ME" in val:
                    raise ValueError(f"{name} must be configured in production.")
            if self.database_url.startswith("sqlite"):
                raise ValueError("SQLite is forbidden in production; configure PostgreSQL.")
        return self

    @property
    def cors_origins_list(self) -> list[str]:
        """Parse comma-separated CORS allowlist."""
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached runtime settings."""
    return Settings()
