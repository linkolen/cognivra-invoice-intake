"""Stores one row per LLM call. The caller gives each attempt its own short transaction."""

import uuid

from sqlalchemy.orm import Session

from invoice_intake_service.domain.extraction_attempt import ExtractionAttempt
from invoice_intake_service.persistence.database_tables import ExtractionAttemptTable


def save_extraction_attempt(
    session: Session, request_id: uuid.UUID, attempt: ExtractionAttempt
) -> None:
    session.add(
        ExtractionAttemptTable(
            id=uuid.uuid4(),
            request_id=request_id,
            invoice_id=None,  # linked later, only if this request stores a new invoice
            attempt_number=attempt.attempt_number,
            outcome=attempt.outcome,
            error_type=attempt.error_type,
            error_message=attempt.error_message,
            input_tokens=attempt.input_tokens,
            output_tokens=attempt.output_tokens,
            cost_usd=attempt.cost_usd,
            duration_ms=attempt.duration_ms,
        )
    )
    session.flush()
