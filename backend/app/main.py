"""FastAPI application factory."""
from __future__ import annotations

import logging

from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse

from app.api.errors import _register_exception_handlers
from app.config import Settings, get_settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sprintboard")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    if settings.is_production and not settings.SECRET_KEY:
        raise RuntimeError(
            "SECRET_KEY must be set via the environment in production mode "
            "(see docs/SECURITY.md). Refusing to start."
        )

    app = FastAPI(
        title="SprintBoard API",
        version="1.0.0",
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
        redoc_url=None,
    )
    _register_exception_handlers(app)

    api = APIRouter(prefix="/api/v1")

    @api.get("/health")
    def health() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    app.include_router(api)

    # Routers for auth, boards, columns, labels, cards are mounted here as
    # they land (Task 6+); the factory is the single place where wiring
    # happens so tests can build a bare app with a fresh database.

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
