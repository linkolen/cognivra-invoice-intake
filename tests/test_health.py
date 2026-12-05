from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine

from invoice_intake_service.main import create_app


def test_health_returns_200_when_database_is_reachable(database_engine: Engine) -> None:
    client = TestClient(create_app(database_engine=database_engine))

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_returns_503_when_database_is_unreachable() -> None:
    # Nothing listens on port 1, so the connection is refused immediately.
    unreachable_engine = create_engine(
        "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none",
        connect_args={"connect_timeout": 2},
    )
    client = TestClient(create_app(database_engine=unreachable_engine))

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "unavailable"}
