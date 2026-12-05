"""Attempt logging: every LLM attempt is stored under its request_id, linked to the invoice
only when the request stored a new one. Uses fakes only; no LLM calls."""

import uuid
from decimal import Decimal

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.domain.extraction_attempt import AttemptOutcome, ExtractionAttempt
from invoice_intake_service.extraction.claude_invoice_extractor import ClaudeInvoiceExtractor
from invoice_intake_service.extraction.invoice_extractor import (
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.persistence.database_tables import Base, ExtractionAttemptTable
from invoice_intake_service.services.invoice_intake_service import InvoiceIntakeService
from invoice_intake_service.settings import Settings
from tests.fakes.fake_anthropic_client import (
    FakeAnthropicClient,
    build_connection_error,
    build_message,
)
from tests.fakes.fake_invoice_extractor import FakeInvoiceExtractor
from tests.services.test_invoice_intake_service import build_extracted


def stored_attempts(
    session_factory: sessionmaker[Session], request_id: uuid.UUID
) -> list[ExtractionAttemptTable]:
    with session_factory() as session:
        return list(
            session.scalars(
                select(ExtractionAttemptTable)
                .where(ExtractionAttemptTable.request_id == request_id)
                .order_by(ExtractionAttemptTable.attempt_number)
            )
        )


def failed_attempt(number: int) -> ExtractionAttempt:
    return ExtractionAttempt(
        attempt_number=number,
        outcome=AttemptOutcome.RETRYABLE_ERROR,
        error_type="APIConnectionError",
        error_message="Connection error.",
    )


def test_models_and_migrations_have_no_drift(database_connection: Connection) -> None:
    context = MigrationContext.configure(database_connection)

    assert compare_metadata(context, Base.metadata) == []


def test_successful_request_stores_its_attempt_linked_to_the_new_invoice(
    session_factory: sessionmaker[Session],
) -> None:
    service = InvoiceIntakeService(FakeInvoiceExtractor(build_extracted()), session_factory)
    request_id = uuid.uuid4()

    invoice = service.process_invoice_text(request_id, "text").invoice

    [row] = stored_attempts(session_factory, request_id)
    assert row.invoice_id == invoice.id
    assert row.outcome is AttemptOutcome.SUCCESS
    assert (row.attempt_number, row.input_tokens, row.output_tokens) == (1, 1500, 500)
    assert row.cost_usd == Decimal("0.008000")
    assert row.created_at is not None


def test_failed_request_keeps_every_attempt_unlinked_and_stores_no_invoice(
    session_factory: sessionmaker[Session],
) -> None:
    attempts = [failed_attempt(1), failed_attempt(2), failed_attempt(3)]
    error = ExtractionUnavailableError("exhausted", attempts, retry_after_seconds=8)
    service = InvoiceIntakeService(FakeInvoiceExtractor(error=error), session_factory)
    request_id = uuid.uuid4()

    with pytest.raises(ExtractionUnavailableError):
        service.process_invoice_text(request_id, "text")

    rows = stored_attempts(session_factory, request_id)
    assert [row.attempt_number for row in rows] == [1, 2, 3]
    assert {row.outcome for row in rows} == {AttemptOutcome.RETRYABLE_ERROR}
    assert {row.invoice_id for row in rows} == {None}
    assert rows[0].error_type == "APIConnectionError"


def test_fatal_request_keeps_its_attempt(session_factory: sessionmaker[Session]) -> None:
    fatal = ExtractionAttempt(
        attempt_number=1, outcome=AttemptOutcome.FATAL_ERROR, error_type="BadRequestError"
    )
    service = InvoiceIntakeService(
        FakeInvoiceExtractor(error=ExtractionFailedError("bad", [fatal])), session_factory
    )
    request_id = uuid.uuid4()

    with pytest.raises(ExtractionFailedError):
        service.process_invoice_text(request_id, "text")

    [row] = stored_attempts(session_factory, request_id)
    assert row.outcome is AttemptOutcome.FATAL_ERROR
    assert row.invoice_id is None


def test_duplicate_request_attempts_stay_unlinked(session_factory: sessionmaker[Session]) -> None:
    service = InvoiceIntakeService(FakeInvoiceExtractor(build_extracted()), session_factory)
    first_request, second_request = uuid.uuid4(), uuid.uuid4()

    first = service.process_invoice_text(first_request, "text")
    second = service.process_invoice_text(second_request, "text")

    assert not second.is_new
    assert stored_attempts(session_factory, first_request)[0].invoice_id == first.invoice.id
    assert stored_attempts(session_factory, second_request)[0].invoice_id is None


def test_retries_are_stored_one_row_per_call(session_factory: sessionmaker[Session]) -> None:
    client = FakeAnthropicClient([build_connection_error(), build_message()])
    settings = Settings(anthropic_api_key="fake", database_url="postgresql+psycopg://u:p@h/d")
    extractor = ClaudeInvoiceExtractor(client, settings, sleep=lambda _: None)  # type: ignore[arg-type]
    service = InvoiceIntakeService(extractor, session_factory)
    request_id = uuid.uuid4()

    invoice = service.process_invoice_text(request_id, "text").invoice

    rows = stored_attempts(session_factory, request_id)
    assert [(row.attempt_number, row.outcome) for row in rows] == [
        (1, AttemptOutcome.RETRYABLE_ERROR),
        (2, AttemptOutcome.SUCCESS),
    ]
    assert {row.invoice_id for row in rows} == {invoice.id}
    assert sum(row.cost_usd for row in rows) == invoice.extraction.cost_usd
