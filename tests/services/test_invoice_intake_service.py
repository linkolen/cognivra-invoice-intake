"""The intake service end to end, with `FakeInvoiceExtractor` (no LLM) and the test database."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.domain.invoice import ExtractedInvoice, InvoiceStatus, LineItem
from invoice_intake_service.domain.rejection_reasons import RejectionReasonCode
from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionError,
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.persistence.database_tables import InvoiceLineItemTable, InvoiceTable
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from tests.fakes.fake_invoice_extractor import FAKE_MODEL, FakeInvoiceExtractor


def build_extracted(**overrides: Any) -> ExtractedInvoice:
    fields: dict[str, Any] = {
        "supplier_name": "Acme Supplies Ltd",
        "invoice_number": "A-100",
        "invoice_date_as_written": "05/03/2026",
        "invoice_date_iso_candidate": "2026-03-05",
        "currency": "EUR",
        "total": Decimal("165.00"),
        "tax_amount": Decimal("15.00"),
        "line_items": [
            LineItem(
                description="Widget",
                quantity=Decimal(2),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            ),
            LineItem(
                description="Gadget",
                quantity=Decimal(1),
                unit_price=Decimal("50.00"),
                amount=Decimal("50.00"),
            ),
        ],
    }
    fields.update(overrides)
    return ExtractedInvoice(**fields)


def count_invoices(session_factory: sessionmaker[Session]) -> tuple[int, int]:
    with session_factory() as session:
        invoices = session.scalar(select(func.count()).select_from(InvoiceTable))
        lines = session.scalar(select(func.count()).select_from(InvoiceLineItemTable))
    return invoices or 0, lines or 0


def make_service(
    session_factory: sessionmaker[Session], **fake_options: Any
) -> tuple[InvoiceIntakeService, FakeInvoiceExtractor]:
    extractor = FakeInvoiceExtractor(**fake_options)
    return InvoiceIntakeService(extractor, session_factory), extractor


def test_valid_invoice_is_extracted_validated_and_stored_as_accepted(
    session_factory: sessionmaker[Session],
) -> None:
    service, extractor = make_service(session_factory, extracted=build_extracted())

    outcome = service.process_invoice_text(uuid.uuid4(), "invoice text", "acme.txt")

    assert outcome.is_new
    assert extractor.received_texts == ["invoice text"]
    invoice = outcome.invoice
    assert invoice.validated.status is InvoiceStatus.ACCEPTED
    assert invoice.validated.rejection_reasons == []
    assert invoice.raw_text == "invoice text"
    assert invoice.source_filename == "acme.txt"
    assert invoice.extraction.llm_model == FAKE_MODEL
    assert invoice.extraction.cost_usd == Decimal("0.008000")
    assert count_invoices(session_factory) == (1, 2)


def test_invalid_invoice_is_stored_as_rejected_with_values_as_extracted(
    session_factory: sessionmaker[Session],
) -> None:
    extracted = build_extracted(total=Decimal("175.00"))
    service, _ = make_service(session_factory, extracted=extracted)

    outcome = service.process_invoice_text(uuid.uuid4(), "invoice text")

    assert outcome.is_new
    assert outcome.invoice.validated.status is InvoiceStatus.REJECTED
    assert [reason.code for reason in outcome.invoice.validated.rejection_reasons] == [
        RejectionReasonCode.TOTALS_MISMATCH
    ]
    assert outcome.invoice.validated.extracted == extracted
    assert count_invoices(session_factory) == (1, 2)


def test_duplicate_returns_the_existing_invoice_without_storing(
    session_factory: sessionmaker[Session],
) -> None:
    first_service, _ = make_service(session_factory, extracted=build_extracted())
    first = first_service.process_invoice_text(uuid.uuid4(), "first text")
    resend_service, resend_extractor = make_service(
        session_factory, extracted=build_extracted(total=Decimal("1.00")), cost_usd=Decimal("1")
    )

    second = resend_service.process_invoice_text(uuid.uuid4(), "resent text")

    assert not second.is_new
    assert second.invoice.id == first.invoice.id
    assert second.invoice.raw_text == "first text"
    assert second.invoice.extraction.cost_usd == Decimal("0.008000")  # existing cost untouched
    assert resend_extractor.received_texts == ["resent text"]  # known cost: LLM still called
    assert count_invoices(session_factory) == (1, 2)


def test_invoices_without_a_number_are_both_stored(
    session_factory: sessionmaker[Session],
) -> None:
    service, _ = make_service(session_factory, extracted=build_extracted(invoice_number=None))

    first = service.process_invoice_text(uuid.uuid4(), "text")
    second = service.process_invoice_text(uuid.uuid4(), "text")

    assert first.is_new and second.is_new
    assert first.invoice.id != second.invoice.id
    assert first.invoice.validated.status is InvoiceStatus.REJECTED
    assert count_invoices(session_factory) == (2, 4)


@pytest.mark.parametrize(
    "error",
    [
        ExtractionUnavailableError("retries exhausted", attempts=[], retry_after_seconds=8),
        ExtractionFailedError("refused", attempts=[]),
    ],
    ids=["unavailable", "failed"],
)
def test_extraction_errors_propagate_and_nothing_is_stored(
    session_factory: sessionmaker[Session], error: ExtractionError
) -> None:
    service, _ = make_service(session_factory, error=error)

    with pytest.raises(type(error)):
        service.process_invoice_text(uuid.uuid4(), "text")

    assert count_invoices(session_factory) == (0, 0)


def test_find_invoice_returns_the_stored_invoice_or_none(
    session_factory: sessionmaker[Session],
) -> None:
    service, _ = make_service(session_factory, extracted=build_extracted())
    stored = service.process_invoice_text(uuid.uuid4(), "text").invoice

    assert service.find_invoice(stored.id) == stored
    assert service.find_invoice(uuid.uuid4()) is None
