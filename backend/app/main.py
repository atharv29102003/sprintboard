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
    app.state.settings = settings  # deps.app_settings resolves the app's Settings
    _register_exception_handlers(app)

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
