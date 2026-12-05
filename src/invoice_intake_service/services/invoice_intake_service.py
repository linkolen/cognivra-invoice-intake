"""The intake use case: extract, then validate, then store or return the existing duplicate.

Transport-agnostic: the HTTP routes call it today; a queue worker could call it unchanged.
"""

import uuid
from typing import NamedTuple

from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.domain.extraction_attempt import ExtractionAttempt
from invoice_intake_service.domain.invoice import Invoice, NewInvoice
from invoice_intake_service.extraction.invoice_extractor import InvoiceExtractor
from invoice_intake_service.persistence.extraction_attempt_repository import (
    save_extraction_attempt,
)
from invoice_intake_service.persistence.invoice_repository import (
    find_invoice_by_id,
    save_invoice_if_new,
)
from invoice_intake_service.validation.invoice_validator import validate_invoice


class IntakeOutcome(NamedTuple):
    invoice: Invoice
    is_new: bool


class InvoiceIntakeService:
    def __init__(
        self, invoice_extractor: InvoiceExtractor, session_factory: sessionmaker[Session]
    ) -> None:
        self._invoice_extractor = invoice_extractor
        self._session_factory = session_factory

    def process_invoice_text(
        self, request_id: uuid.UUID, invoice_text: str, source_filename: str | None = None
    ) -> IntakeOutcome:
        """Run one invoice through the pipeline.

        Extraction errors (`ExtractionUnavailableError`, `ExtractionFailedError`) propagate and
        nothing is written to `invoices`. A rejected invoice is a normal outcome and is stored.
        Every LLM attempt is stored under `request_id` as it happens, whatever the outcome.
        """

        def store_attempt(attempt: ExtractionAttempt) -> None:
            # Its own short transaction: kept even if the request fails later.
            with self._session_factory() as session, session.begin():
                save_extraction_attempt(session, request_id, attempt)

        extraction = self._invoice_extractor.extract_invoice_fields(
            invoice_text, on_attempt=store_attempt
        )
        new_invoice = NewInvoice(
            source_filename=source_filename,
            raw_text=invoice_text,
            validated=validate_invoice(extraction.extracted),
            extraction=extraction.record,
        )
        with self._session_factory() as session, session.begin():
            saved = save_invoice_if_new(session, new_invoice, request_id)
        return IntakeOutcome(invoice=saved.invoice, is_new=saved.is_new)

    def find_invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        with self._session_factory() as session:
            return find_invoice_by_id(session, invoice_id)
