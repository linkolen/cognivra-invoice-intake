from fastapi import FastAPI


def create_app() -> FastAPI:
    """Build the FastAPI app and wire its routes."""
    app = FastAPI(title="Invoice Intake Service", version="0.1.0")

    @app.get("/health", tags=["health"])
    def check_health() -> dict[str, str]:
        # Liveness only for now; the database check is added in M3.
        return {"status": "ok"}

    return app


app = create_app()
