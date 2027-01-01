"""FastAPI application factory."""

from __future__ import annotations

import logging

from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse

from app.api.errors import _register_exception_handlers
from app.config import RECOGNIZED_ENVIRONMENTS, Settings, get_settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sprintboard")

class SanitizeExceptionFilter(logging.Filter):
    """Idempotent filter to prevent Uvicorn from leaking exception secrets."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.exc_info or record.exc_text:
            exc_type = record.exc_info[0] if record.exc_info else None
            name = (
                exc_type.__name__
                if exc_type is not None
                else "UnknownError"
            )

            record.msg = f"unhandled server error: {name}"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
            record.stack_info = None

        return True

# Publicly documented values that must never sign production tokens.
# Compared case-insensitively; includes the value shipped in
# backend/.env.example and the key used by the public test fixtures.
_PLACEHOLDER_SECRET_KEYS = frozenset(
    {
        "change-me-in-production",
        "change-me",
        "changeme",
        "secret",
        "secret-key",
        "dev-secret",
        "insecure",
        "test-secret-key-do-not-use-in-prod",
    }
)

# HS256 keys under 32 bytes are brute-forceable. Length alone is not
# entropy: production keys must be generated cryptographically randomly
# (command documented in backend/.env.example).
_MIN_SECRET_KEY_BYTES = 32


def _refuse_to_start(field: str, reason: str) -> None:
    """Refuse startup, naming the offending field but never its value."""
    raise RuntimeError(f"{field}: {reason}")


def _validate_startup_configuration(settings: Settings) -> None:
    """Fail-fast configuration checks, run before the app is ever served.

    An unrecognized ENV is rejected in *every* mode so a configuration typo
    cannot silently disable the production protections below. In production
    additionally: the secret key must be non-empty, free of surrounding
    whitespace, not a known placeholder, not a repeated single character,
    and at least 32 UTF-8 bytes; both token TTLs must be positive.
    """
    if settings.ENV.strip().lower() not in RECOGNIZED_ENVIRONMENTS:
        _refuse_to_start(
            "ENV",
            "must be one of: development, test, prod, production "
            "(case-insensitive, surrounding whitespace ignored). "
            "Refusing to start.",
        )
    if not settings.is_production:
        return

    key = settings.SECRET_KEY
    if key is None or key.strip() == "":
        _refuse_to_start(
            "SECRET_KEY",
            "must be set to a non-empty value in production mode; generate "
            "a cryptographically random key (command in backend/.env.example). "
            "Refusing to start.",
        )
    elif key != key.strip():
        _refuse_to_start(
            "SECRET_KEY",
            "must not contain leading or trailing whitespace. Refusing to start.",
        )
    elif key.lower() in _PLACEHOLDER_SECRET_KEYS:
        _refuse_to_start(
            "SECRET_KEY",
            "is a known placeholder value; generate a cryptographically "
            "random key (command in backend/.env.example). "
            "Refusing to start.",
        )
    elif len(set(key)) == 1:
        _refuse_to_start(
            "SECRET_KEY",
            "must not consist of a single repeated character. Refusing to start.",
        )
    elif len(key.encode("utf-8")) < _MIN_SECRET_KEY_BYTES:
        _refuse_to_start(
            "SECRET_KEY",
            f"must be at least {_MIN_SECRET_KEY_BYTES} UTF-8 bytes in "
            "production mode; generate a cryptographically random key "
            "(command in backend/.env.example). Refusing to start.",
        )

    if settings.ACCESS_TOKEN_TTL <= 0:
        _refuse_to_start(
            "ACCESS_TOKEN_TTL",
            "must be a positive integer in production mode. Refusing to start.",
        )
    if settings.REFRESH_TOKEN_TTL <= 0:
        _refuse_to_start(
            "REFRESH_TOKEN_TTL",
            "must be a positive integer in production mode. Refusing to start.",
        )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    _validate_startup_configuration(settings)

    app = FastAPI(
        title="SprintBoard API",
        version="1.0.0",
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
    )
    app.state.settings = settings  # deps.app_settings resolves the app's Settings
    _register_exception_handlers(app)

    # Remediate server-level logging leakage (Phase 1D).
    uv_logger = logging.getLogger("uvicorn.error")
    if not any(
        isinstance(f, SanitizeExceptionFilter) for f in uv_logger.filters
    ):
        uv_logger.addFilter(SanitizeExceptionFilter())

    api = APIRouter(prefix="/api/v1")

    @api.get("/health")
    def health() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    app.include_router(api)

    # Task 6: auth + boards + columns + labels routers (cards land in Task 7).
    from app.api import auth as auth_api
    from app.api import boards as boards_api
    from app.api import columns as columns_api
    from app.api import labels as labels_api

    app.include_router(auth_api.router, prefix="/api/v1")
    app.include_router(auth_api.me_router, prefix="/api/v1")
    app.include_router(boards_api.router, prefix="/api/v1")
    app.include_router(columns_api.router, prefix="/api/v1")
    app.include_router(labels_api.router, prefix="/api/v1")

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
