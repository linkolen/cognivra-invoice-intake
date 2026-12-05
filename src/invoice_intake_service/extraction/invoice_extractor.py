"""The swap point between the service and any LLM provider.

An extractor turns invoice text into an `ExtractedInvoice` and reports every attempt it made,
so the caller can log attempts and charge their cost to the invoice.
"""

from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from invoice_intake_service.domain.invoice import ExtractedInvoice, ExtractionRecord


class AttemptOutcome(StrEnum):
    SUCCESS = "success"
    RETRYABLE_ERROR = "retryable_error"
    FATAL_ERROR = "fatal_error"


class ExtractionAttempt(BaseModel):
    """One LLM call, successful or not. Mirrors a future `extraction_attempts` row."""

    model_config = ConfigDict(frozen=True)

    attempt_number: int
    outcome: AttemptOutcome
    error_type: str | None = None
    error_message: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    duration_ms: int = 0


class ExtractionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    extracted: ExtractedInvoice
    # Tokens and cost in `record` are summed over every attempt, failed ones included.
    record: ExtractionRecord
    attempts: list[ExtractionAttempt] = Field(default_factory=list)


class ExtractionError(Exception):
    """Extraction did not produce an invoice. Carries every attempt for logging."""

    def __init__(self, message: str, attempts: list[ExtractionAttempt]) -> None:
        super().__init__(message)
        self.attempts = attempts


class ExtractionUnavailableError(ExtractionError):
    """Every attempt failed with a transient error. The API answers 503."""

    def __init__(
        self, message: str, attempts: list[ExtractionAttempt], retry_after_seconds: float | None
    ) -> None:
        super().__init__(message, attempts)
        self.retry_after_seconds = retry_after_seconds


class ExtractionFailedError(ExtractionError):
    """A non-retryable error (bad request, auth, refusal). The API answers 502."""


class LlmReplyError(Exception):
    """The LLM answered, but the reply is unusable. Tokens were still spent and are billed."""

    def __init__(self, message: str, input_tokens: int, output_tokens: int) -> None:
        super().__init__(message)
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class TruncatedOutputError(LlmReplyError):
    """`stop_reason == "max_tokens"`: the output did not fit."""


class RefusalError(LlmReplyError):
    """`stop_reason == "refusal"`, after any server-side fallback."""


class MalformedOutputError(LlmReplyError):
    """The reply does not validate against the output schema."""


class InvoiceExtractor(Protocol):
    def extract_invoice_fields(self, invoice_text: str) -> ExtractionResult:
        """Return the fields as written, or raise an `ExtractionError` subclass."""
        ...
