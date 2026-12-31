"""Application settings.

Values come from the environment (or ``.env`` in development) and can be
overridden per-process. In tests the fixture in ``tests/conftest.py``
constructs a dedicated Settings instance pointing at a temp SQLite file,
so no ``.env`` is ever read by the test suite.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Environment names accepted by the application. Classification is
# case-insensitive and ignores surrounding whitespace. Any other value is
# rejected at application startup (see ``create_app`` in app.main) so a
# typo such as "prodction" cannot silently disable the production
# protections. "prod" is the short alias for "production"; "test" is the
# name used by the test fixtures.
RECOGNIZED_ENVIRONMENTS = frozenset({"development", "test", "prod", "production"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # -- database ----------------------------------------------------------
    # Default is a local SQLite file (ADR-002). In production set this to
    # e.g. postgresql+psycopg://user:pass@host:5432/sprintboard.
    DATABASE_URL: str = Field(default="sqlite:///./sprintboard.db")

    # -- secrets -----------------------------------------------------------
    # HS256 key for access tokens. MUST be supplied via the environment in
    # production; unset, empty, weak or placeholder values abort startup in
    # production mode (``_validate_startup_configuration`` in app.main).
    # The 32-byte minimum is a floor, not an entropy guarantee: generate
    # production keys cryptographically (command in .env.example).
    SECRET_KEY: str | None = Field(default=None)

    # -- token lifetimes (ADR-005) ------------------------------------------
    ACCESS_TOKEN_TTL: int = Field(default=900, description="15 minutes, seconds")
    REFRESH_TOKEN_TTL: int = Field(default=604800, description="7 days, seconds")

    # -- rate limiting (dev-grade in-memory limiter, ADR risk table) --------
    RATE_LIMIT: int = Field(default=5, description="max login attempts per window")
    RATE_WINDOW: int = Field(default=60, description="sliding window, seconds")

    # -- environment flag ----------------------------------------------------
    # Recognized names (see RECOGNIZED_ENVIRONMENTS); unrecognized values are
    # rejected at application startup, so they can never be reached here.
    ENV: str = Field(default="development")

    @property
    def is_production(self) -> bool:
        return self.ENV.strip().lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
