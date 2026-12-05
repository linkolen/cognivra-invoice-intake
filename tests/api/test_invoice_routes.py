"""HTTP contract of /v1/invoices with the FastAPI TestClient, `FakeInvoiceExtractor` and the
test database. No LLM calls."""

import json
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionError,
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.main import create_app
from invoice_intake_service.persistence.database_tables import InvoiceTable
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from tests.fakes.fake_invoice_extractor import FAKE_MODEL, FAKE_PROMPT_VERSION, FakeInvoiceExtractor
from tests.services.test_invoice_intake_service import build_extracted

SAMPLES_DIRECTORY = Path(__file__).resolve().parents[2] / "samples_v0.1"

RESPONSE_FIELDS = {
    "invoice_id", "status", "rejection_reasons", "supplier_name", "invoice_number",
    "invoice_date", "invoice_date_as_written", "currency", "total", "tax_amount", "line_items",
    "llm_model", "prompt_version", "input_tokens", "output_tokens", "cost_usd", "created_at",
}  # fmt: skip


def make_client(
    database_engine: Engine, session_factory: sessionmaker[Session], **fake_options: Any
) -> tuple[TestClient, FakeInvoiceExtractor]:
    extractor = FakeInvoiceExtractor(**fake_options)
    service = InvoiceIntakeService(extractor, session_factory)
    return TestClient(create_app(database_engine, service)), extractor


def count_invoices(session_factory: sessionmaker[Session]) -> int:
    with session_factory() as session:
        return session.scalar(select(func.count()).select_from(InvoiceTable)) or 0


# POST: new invoices


def test_new_accepted_invoice_returns_201_with_the_spec_response(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, _ = make_client(database_engine, session_factory, extracted=build_extracted())

    response = client.post(
        "/v1/invoices", json={"invoice_text": "invoice text", "source_filename": "a.txt"}
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    uuid.UUID(body["invoice_id"])
    assert body["status"] == "accepted"
    assert body["rejection_reasons"] == []
    assert body["supplier_name"] == "Acme Supplies Ltd"
    assert body["invoice_number"] == "A-100"
    assert body["invoice_date"] == "2026-03-05"
    assert body["invoice_date_as_written"] == "05/03/2026"
    assert body["currency"] == "EUR"
    assert body["total"] == "165.00"
    assert body["tax_amount"] == "15.00"
    assert body["line_items"] == [
        {"position": 1, "description": "Widget", "quantity": "2", "unit_price": "50.00",
         "amount": "100.00"},
        {"position": 2, "description": "Gadget", "quantity": "1", "unit_price": "50.00",
         "amount": "50.00"},
    ]  # fmt: skip
    assert body["llm_model"] == FAKE_MODEL
    assert body["prompt_version"] == FAKE_PROMPT_VERSION
    assert (body["input_tokens"], body["output_tokens"]) == (1500, 500)
    assert body["cost_usd"] == "0.008000"


def test_decimals_are_strings_exactly_as_stored(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    extracted = build_extracted(total=Decimal("1842.30"), tax_amount=Decimal("240.300"))
    client, _ = make_client(database_engine, session_factory, extracted=extracted)

    body = client.post("/v1/invoices", json={"invoice_text": "text"}).json()

    assert body["total"] == "1842.30"
    assert body["tax_amount"] == "240.300"
    assert isinstance(body["line_items"][0]["amount"], str)


def test_rejected_invoice_is_a_201_with_reasons(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    extracted = build_extracted(
        invoice_date_as_written="30/02/2026", invoice_date_iso_candidate="2026-02-30"
    )
    client, _ = make_client(database_engine, session_factory, extracted=extracted)

    response = client.post("/v1/invoices", json={"invoice_text": "text"})

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "rejected"
    assert body["invoice_date"] is None
    assert body["invoice_date_as_written"] == "30/02/2026"
    assert body["rejection_reasons"] == [
        {
            "code": "INVALID_INVOICE_DATE",
            "message": "Invoice date is not a valid date.",
            "detail": {
                "invoice_date_as_written": "30/02/2026",
                "invoice_date_iso_candidate": "2026-02-30",
            },
        }
    ]


def test_response_covers_every_field_the_evaluator_scores(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    expected_sample = json.loads((SAMPLES_DIRECTORY / "expected.json").read_text())[0]
    scored_fields = set(expected_sample) - {"file", "rejection_reason"}
    scored_line_fields = set(expected_sample["line_items"][0])
    client, _ = make_client(database_engine, session_factory, extracted=build_extracted())

    body = client.post("/v1/invoices", json={"invoice_text": "text"}).json()

    assert scored_fields <= set(body)
    assert scored_line_fields <= set(body["line_items"][0])


# POST: duplicates


def test_duplicate_returns_200_with_the_same_invoice_and_no_new_row(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, extractor = make_client(database_engine, session_factory, extracted=build_extracted())

    first = client.post("/v1/invoices", json={"invoice_text": "text"})
    second = client.post("/v1/invoices", json={"invoice_text": "text"})

    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json() == first.json()
    assert count_invoices(session_factory) == 1
    assert len(extractor.received_texts) == 2


def test_invoices_without_a_number_are_never_deduplicated(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, _ = make_client(
        database_engine, session_factory, extracted=build_extracted(invoice_number=None)
    )

    first = client.post("/v1/invoices", json={"invoice_text": "text"})
    second = client.post("/v1/invoices", json={"invoice_text": "text"})

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json()["invoice_id"] != second.json()["invoice_id"]
    assert first.json()["rejection_reasons"][0]["code"] == "MISSING_INVOICE_NUMBER"


# POST: LLM failures


def test_exhausted_retries_return_503_with_retry_after_and_store_nothing(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    error = ExtractionUnavailableError("exhausted", attempts=[], retry_after_seconds=3.2)
    client, _ = make_client(database_engine, session_factory, error=error)

    response = client.post("/v1/invoices", json={"invoice_text": "text"})

    assert response.status_code == 503
    assert response.headers["retry-after"] == "4"
    uuid.UUID(response.json()["request_id"])
    assert count_invoices(session_factory) == 0


def test_fatal_llm_error_returns_502_with_request_id_and_stores_nothing(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    error: ExtractionError = ExtractionFailedError("bad request", attempts=[])
    client, _ = make_client(database_engine, session_factory, error=error)

    response = client.post("/v1/invoices", json={"invoice_text": "text"})

    assert response.status_code == 502
    uuid.UUID(response.json()["request_id"])
    assert "retry-after" not in response.headers
    assert count_invoices(session_factory) == 0


# POST: request validation


@pytest.mark.parametrize("payload", [{}, {"invoice_text": None}, {"source_filename": "a.txt"}])
def test_missing_invoice_text_is_422_and_no_llm_call(
    database_engine: Engine, session_factory: sessionmaker[Session], payload: dict[str, Any]
) -> None:
    client, extractor = make_client(database_engine, session_factory)

    response = client.post("/v1/invoices", json=payload)

    assert response.status_code == 422
    assert extractor.received_texts == []


# GET


def test_get_returns_the_stored_result(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, _ = make_client(database_engine, session_factory, extracted=build_extracted())
    created = client.post("/v1/invoices", json={"invoice_text": "text"}).json()

    response = client.get(f"/v1/invoices/{created['invoice_id']}")

    assert response.status_code == 200
    assert response.json() == created


def test_get_unknown_invoice_is_404(
    database_engine: Engine, session_factory: sessionmaker[Session]
) -> None:
    client, _ = make_client(database_engine, session_factory)

    assert client.get(f"/v1/invoices/{uuid.uuid4()}").status_code == 404
    assert client.get("/v1/invoices/not-a-uuid").status_code == 422
