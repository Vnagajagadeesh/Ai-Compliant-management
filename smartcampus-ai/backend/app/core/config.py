"""
SmartCampus AI — Application Configuration

All settings are loaded from environment variables.
Secrets (DATABASE_URL, SMTP password, JWT secret) are NEVER hard-coded or logged.
"""

import os
import secrets
from functools import lru_cache
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings

_DEV_FALLBACK_JWT_SECRET = secrets.token_urlsafe(32)
_DEV_FALLBACK_APP_SECRET = secrets.token_urlsafe(32)


class Settings(BaseSettings):
    """
    Central configuration loaded exclusively from environment variables / .env file.
    Sensitive fields use repr=False to prevent accidental exposure in logs or repr().
    """

    # --- Application ---
    app_name: str = "SmartCampus AI"
    app_env: str = "development"
    secret_key: str = Field(default="", repr=False)
    debug: bool = False
    cors_origins: List[str] = [
        "http://localhost:3000",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "https://ai-compliant-management.vercel.app",
    ]

    # --- Database ---
    # Local development defaults to local SQLite.
    # Production (VERCEL=1 or APP_ENV=production) MUST explicitly set a PostgreSQL DATABASE_URL.
    database_url: str = Field(default="", repr=False)

    # --- SMTP / Email ---
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = Field(default="", repr=False)
    email_from: str = ""
    email_from_name: str = "SmartCampus AI"
    email_enabled: bool = False

    # --- Voice Agent ---
    voice_agent_id: str = "-P2vKX2Tc3Zk_oW6XcnI"
    voice_agent_fallback_id: str = "P2YJQU8i3wOC75sAJ3f"

    # --- JWT ---
    jwt_secret_key: str = Field(default="", repr=False)
    jwt_algorithm: str = "HS256"
    jwt_expiration_minutes: int = 1440  # 24 hours

    # --- Optional Supabase Auth Integration ---
    supabase_url: str = ""
    supabase_jwt_secret: str = Field(default="", repr=False)

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_db_url(cls, v: str) -> str:
        val = (v or "").strip()
        if val.startswith("postgres://"):
            return "postgresql://" + val[len("postgres://"):]
        return val

    @property
    def is_production(self) -> bool:
        return bool(os.environ.get("VERCEL")) or self.app_env.strip().lower() == "production"

    @property
    def effective_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        if self.is_production:
            raise RuntimeError(
                "DATABASE_URL must be configured with a persistent PostgreSQL URL in production; "
                "temporary SQLite fallback is disabled."
            )
        return "sqlite:///./smartcampus.db"

    @property
    def is_postgres(self) -> bool:
        return self.effective_database_url.startswith("postgresql")

    @property
    def effective_jwt_secret(self) -> str:
        if self.jwt_secret_key:
            return self.jwt_secret_key
        if self.is_production:
            raise RuntimeError("JWT_SECRET_KEY must be configured in production.")
        return _DEV_FALLBACK_JWT_SECRET

    @property
    def effective_secret_key(self) -> str:
        if self.secret_key:
            return self.secret_key
        if self.is_production:
            raise RuntimeError("SECRET_KEY must be configured in production.")
        return _DEV_FALLBACK_APP_SECRET

    def validate_production_config(self) -> None:
        """Fail closed if production is missing required PostgreSQL or signing secrets."""
        if not self.is_production:
            return
        db_url = self.effective_database_url
        if db_url.startswith("sqlite"):
            raise RuntimeError(
                "SQLite is not permitted in production. Configure a persistent PostgreSQL DATABASE_URL."
            )
        _ = self.effective_jwt_secret
        _ = self.effective_secret_key

    @property
    def is_email_configured(self) -> bool:
        """Check whether SMTP credentials are actually provided."""
        return bool(
            self.smtp_username
            and self.smtp_password
            and self.email_from
            and self.email_enabled
        )

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
        "extra": "ignore",
    }


@lru_cache()
def get_settings() -> Settings:
    """Cached singleton settings instance."""
    return Settings()
