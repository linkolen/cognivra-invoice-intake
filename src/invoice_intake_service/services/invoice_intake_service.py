"""The intake use case: extract, then validate, then store or return the existing duplicate.

Transport-agnostic: the HTTP routes call it today; a queue worker could call it unchanged.
"""

import logging
import uuid
from typing import NamedTuple

from sqlalchemy.orm import Session, sessionmaker

from invoice_intake_service.domain.extraction_attempt import ExtractionAttempt
from invoice_intake_service.domain.invoice import Invoice, NewInvoice
from invoice_intake_service.extraction.invoice_extractor import ExtractionError, InvoiceExtractor
from invoice_intake_service.persistence.extraction_attempt_repository import (
    save_extraction_attempt,
)
from invoice_intake_service.persistence.invoice_repository import (
    find_invoice_by_id,
    save_invoice_if_new,
)
from invoice_intake_service.validation.invoice_validator import validate_invoice

logger = logging.getLogger(__name__)


class IntakeOutcome(NamedTuple):
    invoice: Invoice
    is_new: bool


class InvoiceTextTooLargeError(Exception):
    """The invoice text exceeds the size cap. Raised before any LLM call; the API answers 413."""

    def __init__(self, actual_bytes: int, max_bytes: int) -> None:
        super().__init__(f"Invoice text is {actual_bytes} bytes; the limit is {max_bytes}.")
        self.actual_bytes = actual_bytes
        self.max_bytes = max_bytes


class InvoiceIntakeService:
    def __init__(
        self,
        invoice_extractor: InvoiceExtractor,
        session_factory: sessionmaker[Session],
        max_invoice_text_bytes: int = 51200,  # MAX_INVOICE_TEXT_BYTES default
    ) -> None:
        self._invoice_extractor = invoice_extractor
        self._session_factory = session_factory
        self._max_invoice_text_bytes = max_invoice_text_bytes

    def process_invoice_text(
        self, request_id: uuid.UUID, invoice_text: str, source_filename: str | None = None
    ) -> IntakeOutcome:
        """Run one invoice through the pipeline.

        Extraction errors (`ExtractionUnavailableError`, `ExtractionFailedError`) propagate and
        nothing is written to `invoices`. A rejected invoice is a normal outcome and is stored.
        Every LLM attempt is stored under `request_id` as it happens, whatever the outcome.
        """

        invoice_text_bytes = len(invoice_text.encode("utf-8"))
        if invoice_text_bytes > self._max_invoice_text_bytes:
            raise InvoiceTextTooLargeError(invoice_text_bytes, self._max_invoice_text_bytes)

        def store_attempt(attempt: ExtractionAttempt) -> None:
            # Its own short transaction: kept even if the request fails later.
            with self._session_factory() as session, session.begin():
                save_extraction_attempt(session, request_id, attempt)
            logger.info(
                "extraction_attempt",
                extra={
                    "request_id": request_id,
                    "attempt_number": attempt.attempt_number,
                    "outcome": attempt.outcome.value,
                    "error_type": attempt.error_type,
                    "input_tokens": attempt.input_tokens,
                    "output_tokens": attempt.output_tokens,
                    "cost_usd": attempt.cost_usd,
                    "duration_ms": attempt.duration_ms,
                },
            )

        try:
            extraction = self._invoice_extractor.extract_invoice_fields(
                invoice_text, on_attempt=store_attempt
            )
        except ExtractionError as error:
            logger.warning(
                "extraction_failed",
                extra={"request_id": request_id, "error_type": type(error).__name__},
            )
            raise
        new_invoice = NewInvoice(
            source_filename=source_filename,
            raw_text=invoice_text,
            validated=validate_invoice(extraction.extracted),
            extraction=extraction.record,
        )
        with self._session_factory() as session, session.begin():
            saved = save_invoice_if_new(session, new_invoice, request_id)
        record = saved.invoice.extraction
        logger.info(
            "invoice_processed",
            extra={
                "request_id": request_id,
                "invoice_id": saved.invoice.id,
                "status": saved.invoice.validated.status.value,
                "is_new": saved.is_new,
                "llm_model": record.llm_model,
                "prompt_version": record.prompt_version,
                "input_tokens": record.input_tokens,
                "output_tokens": record.output_tokens,
                "cost_usd": record.cost_usd,
            },
        )
        return IntakeOutcome(invoice=saved.invoice, is_new=saved.is_new)

    def find_invoice(self, invoice_id: uuid.UUID) -> Invoice | None:
        with self._session_factory() as session:
            return find_invoice_by_id(session, invoice_id)
