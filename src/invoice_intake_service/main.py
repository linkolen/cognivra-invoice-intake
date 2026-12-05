from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from sqlalchemy import Engine

from invoice_intake_service.persistence.database_session import (
    check_database_connection,
    create_database_engine,
)
from invoice_intake_service.settings import get_settings


def create_app(database_engine: Engine | None = None) -> FastAPI:
    """Build the FastAPI app and wire its dependencies.

    Tests pass their own engine. Otherwise the engine is created from settings at startup,
    so importing this module needs no environment.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if database_engine is not None:
            yield
            return
        engine = create_database_engine(get_settings().database_url.get_secret_value())
        app.state.database_engine = engine
        yield
        engine.dispose()

    app = FastAPI(title="Invoice Intake Service", version="0.1.0", lifespan=lifespan)
    if database_engine is not None:
        app.state.database_engine = database_engine

    @app.get("/health", tags=["health"])
    def check_health(request: Request, response: Response) -> dict[str, str]:
        if check_database_connection(request.app.state.database_engine):
            return {"status": "ok", "database": "ok"}
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", "database": "unavailable"}

    return app


app = create_app()
