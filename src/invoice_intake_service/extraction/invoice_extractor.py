"""The swap point between the service and any LLM provider.

An extractor turns invoice text into an `ExtractedInvoice` and reports every attempt it made,
so the caller can log attempts and charge their cost to the invoice.
"""

from collections.abc import Callable
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from invoice_intake_service.domain.extraction_attempt import (  # re-exported
    AttemptOutcome as AttemptOutcome,
)
from invoice_intake_service.domain.extraction_attempt import (
    ExtractionAttempt as ExtractionAttempt,
)
from invoice_intake_service.domain.invoice import ExtractedInvoice, ExtractionRecord

AttemptListener = Callable[[ExtractionAttempt], None]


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
        self, message: str, attempts: list[ExtractionAttempt], retry_after_seconds: float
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
    def extract_invoice_fields(
        self, invoice_text: str, on_attempt: AttemptListener | None = None
    ) -> ExtractionResult:
        """Return the fields as written, or raise an `ExtractionError` subclass.

        `on_attempt` is called right after every attempt, so attempts can be stored as they
        happen rather than only at the end.
        """
        ...
