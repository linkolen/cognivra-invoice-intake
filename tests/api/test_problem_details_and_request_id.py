"""RFC 7807 error bodies and X-Request-ID. Fake extractor and test database; no LLM calls."""

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.main import create_app
from invoice_intake_service.persistence.database_tables import ExtractionAttemptTable
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from tests.fakes.fake_invoice_extractor import FakeInvoiceExtractor
from tests.services.test_invoice_intake_service import build_extracted

PROBLEM_FIELDS = {"type", "title", "status", "detail", "request_id"}


def make_client(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
    extractor: Any = None,
) -> TestClient:
    service = InvoiceIntakeService(
        extractor or FakeInvoiceExtractor(build_extracted()), session_factory
    )
    return TestClient(create_app(database_engine, service), raise_server_exceptions=False)


def assert_problem(response: Any, status_code: int) -> dict[str, Any]:
    assert response.status_code == status_code
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert set(body) >= PROBLEM_FIELDS
    assert body["status"] == status_code
    assert body["request_id"] == response.headers["x-request-id"]
    return body


# RFC 7807 bodies


def test_unknown_invoice_is_a_404_problem(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client = make_client(database_engine, session_factory)

    body = assert_problem(client.get(f"/v1/invoices/{uuid.uuid4()}"), 404)

    assert body["type"] == "about:blank"
    assert body["title"] == "Not Found"
    assert body["detail"] == "Invoice not found."


def test_validation_error_is_a_422_problem_that_never_echoes_the_input(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client = make_client(database_engine, session_factory)

    response = client.post("/v1/invoices", json={"invoice_text": ["SECRET INVOICE CONTENT"]})

    body = assert_problem(response, 422)
    assert body["errors"][0]["loc"] == ["body", "invoice_text"]
    assert set(body["errors"][0]) == {"loc", "msg", "type"}
    assert "SECRET" not in response.text


def test_exhausted_retries_are_a_503_problem_with_retry_after(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    error = ExtractionUnavailableError("exhausted", attempts=[], retry_after_seconds=7.5)
    client = make_client(database_engine, session_factory, FakeInvoiceExtractor(error=error))

    response = client.post("/v1/invoices", json={"invoice_text": "text"})

    body = assert_problem(response, 503)
    assert body["type"] == "urn:invoice-intake:problem:extraction-unavailable"
    assert response.headers["retry-after"] == "8"


def test_fatal_llm_error_is_a_502_problem(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    error = ExtractionFailedError("refused", attempts=[])
    client = make_client(database_engine, session_factory, FakeInvoiceExtractor(error=error))

    body = assert_problem(client.post("/v1/invoices", json={"invoice_text": "text"}), 502)

    assert body["type"] == "urn:invoice-intake:problem:extraction-failed"


class _BrokenExtractor:
    def extract_invoice_fields(self, invoice_text: str, on_attempt: Any = None) -> Any:
        raise RuntimeError("internal detail that must not reach the client")


def test_unexpected_error_is_a_500_problem_without_internals(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client = make_client(database_engine, session_factory, _BrokenExtractor())

    response = client.post("/v1/invoices", json={"invoice_text": "text"})

    body = assert_problem(response, 500)
    assert body["detail"] == "An unexpected error occurred."
    assert "internal detail" not in response.text


# X-Request-ID


def test_a_request_id_is_generated_and_echoed(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client = make_client(database_engine, session_factory)

    for response in (
        client.get("/health"),
        client.post("/v1/invoices", json={"invoice_text": "t"}),
    ):
        uuid.UUID(response.headers["x-request-id"])


def test_a_client_uuid_request_id_is_reused_and_stored_with_the_attempts(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client = make_client(database_engine, session_factory)
    request_id = str(uuid.uuid4())

    response = client.post(
        "/v1/invoices", json={"invoice_text": "text"}, headers={"X-Request-ID": request_id}
    )

    assert response.headers["x-request-id"] == request_id
    with session_factory() as session:
        stored = session.scalars(
            select(ExtractionAttemptTable.request_id).where(
                ExtractionAttemptTable.invoice_id == uuid.UUID(response.json()["invoice_id"])
            )
        ).all()
    assert [str(value) for value in stored] == [request_id]


def test_a_non_uuid_request_id_is_replaced(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client = make_client(database_engine, session_factory)

    response = client.get("/health", headers={"X-Request-ID": "not-a-uuid; DROP TABLE"})

    assert response.headers["x-request-id"] != "not-a-uuid; DROP TABLE"
    uuid.UUID(response.headers["x-request-id"])
