"""FastAPI application factory for the CenterManager server skeleton."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from centermanager_server.db import create_database_engine, create_session_factory
from centermanager_server.settings import Settings

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API app and its PostgreSQL resources from validated settings."""
    config = settings or Settings()
    engine = create_database_engine(config.database_url.get_secret_value())
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="CenterManager Server", lifespan=lifespan)
    app.state.settings = config
    app.state.engine = engine
    app.state.session_factory = session_factory

    @app.get("/api/v1/health")
    def health() -> JSONResponse:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.exception("Server health check could not reach PostgreSQL")
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "db": "error"},
            )
        return JSONResponse(
            status_code=200,
            content={"status": "ok", "db": "ok"},
        )

    return app
