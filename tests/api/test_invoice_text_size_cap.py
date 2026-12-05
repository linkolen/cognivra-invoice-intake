"""Input size cap: invoice_text over MAX_INVOICE_TEXT_BYTES (UTF-8) is a 413, no LLM call."""

from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.main import create_app
from invoice_intake_service.persistence.database_tables import (
    ExtractionAttemptTable,
    InvoiceTable,
)
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from tests.fakes.fake_invoice_extractor import FakeInvoiceExtractor
from tests.services.test_invoice_intake_service import build_extracted

DEFAULT_CAP_BYTES = 51200


def make_client(
    database_engine: Engine, session_factory: sessionmaker[Session], **service_options: int
) -> tuple[TestClient, FakeInvoiceExtractor]:
    extractor = FakeInvoiceExtractor(build_extracted(invoice_number=None))
    service = InvoiceIntakeService(extractor, session_factory, **service_options)
    return TestClient(create_app(database_engine, service)), extractor


def count_rows(session_factory: sessionmaker[Session], table: type) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(table)) or 0


def test_text_at_the_cap_is_accepted(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, extractor = make_client(database_engine, session_factory)

    response = client.post("/v1/invoices", json={"invoice_text": "x" * DEFAULT_CAP_BYTES})

    assert response.status_code == 201
    assert len(extractor.received_texts) == 1


def test_text_over_the_cap_is_a_413_problem_with_no_llm_call_and_nothing_stored(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, extractor = make_client(database_engine, session_factory)

    response = client.post("/v1/invoices", json={"invoice_text": "x" * (DEFAULT_CAP_BYTES + 1)})

    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert body["type"] == "urn:invoice-intake:problem:invoice-text-too-large"
    assert body["detail"] == "invoice_text is 51201 bytes (UTF-8); the limit is 51200."
    assert body["request_id"] == response.headers["x-request-id"]
    assert extractor.received_texts == []
    assert count_rows(session_factory, InvoiceTable) == 0
    assert count_rows(session_factory, ExtractionAttemptTable) == 0


def test_the_cap_counts_utf8_bytes_not_characters(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, extractor = make_client(database_engine, session_factory)
    text = "é" * (DEFAULT_CAP_BYTES // 2 + 1)  # under the cap in characters, over it in bytes

    response = client.post("/v1/invoices", json={"invoice_text": text})

    assert len(text) < DEFAULT_CAP_BYTES
    assert response.status_code == 413
    assert extractor.received_texts == []


def test_the_cap_comes_from_configuration(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, _ = make_client(database_engine, session_factory, max_invoice_text_bytes=10)

    assert client.post("/v1/invoices", json={"invoice_text": "x" * 10}).status_code == 201
    assert client.post("/v1/invoices", json={"invoice_text": "x" * 11}).status_code == 413
