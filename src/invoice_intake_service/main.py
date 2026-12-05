from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response, status
from sqlalchemy import Engine

from invoice_intake_service.api.invoice_routes import router as invoice_router
from invoice_intake_service.api.problem_details import register_problem_handlers
from invoice_intake_service.api.request_context import track_request
from invoice_intake_service.extraction.claude_invoice_extractor import (
    create_claude_invoice_extractor,
)
from invoice_intake_service.persistence.database_session import (
    check_database_connection,
    create_database_engine,
    create_session_factory,
)
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from invoice_intake_service.settings import get_settings


def create_app(
    database_engine: Engine | None = None,
    invoice_intake_service: InvoiceIntakeService | None = None,
) -> FastAPI:
    """Build the FastAPI app and wire its dependencies.

    Tests pass their own engine and service (with a fake extractor). Otherwise both are built
    from settings at startup, so importing this module needs no environment.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if database_engine is not None:
            yield
            return
        settings = get_settings()
        engine = create_database_engine(settings.database_url.get_secret_value())
        app.state.database_engine = engine
        app.state.invoice_intake_service = InvoiceIntakeService(
            invoice_extractor=create_claude_invoice_extractor(settings),
            session_factory=create_session_factory(engine),
            max_invoice_text_bytes=settings.max_invoice_text_bytes,
        )
        yield
        engine.dispose()

    app = FastAPI(title="Invoice Intake Service", version="0.1.0", lifespan=lifespan)
    if database_engine is not None:
        app.state.database_engine = database_engine
    if invoice_intake_service is not None:
        app.state.invoice_intake_service = invoice_intake_service

    @app.get("/health", tags=["health"])
    def check_health(request: Request, response: Response) -> dict[str, str]:
        if check_database_connection(request.app.state.database_engine):
            return {"status": "ok", "database": "ok"}
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {"status": "unavailable", "database": "unavailable"}

    app.include_router(invoice_router)
    register_problem_handlers(app)
    app.middleware("http")(track_request)
    return app


app = create_app()
