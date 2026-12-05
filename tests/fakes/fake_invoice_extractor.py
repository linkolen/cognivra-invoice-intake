"""Test double for `InvoiceExtractor`. Never calls an LLM."""

from decimal import Decimal

from invoice_intake_service.domain.invoice import ExtractedInvoice, ExtractionRecord
from invoice_intake_service.extraction.invoice_extractor import (
    AttemptListener,
    AttemptOutcome,
    ExtractionAttempt,
    ExtractionError,
    ExtractionResult,
)

FAKE_MODEL = "fake-extractor"
FAKE_PROMPT_VERSION = "fake-prompt-1"


class FakeInvoiceExtractor:
    """Returns a preset `ExtractedInvoice`, or raises a preset `ExtractionError`.

    Records every text it was asked to extract, so tests can assert on calls.
    """

    def __init__(
        self,
        extracted: ExtractedInvoice | None = None,
        error: ExtractionError | None = None,
        cost_usd: Decimal = Decimal("0.008000"),
    ) -> None:
        self._extracted = extracted if extracted is not None else ExtractedInvoice()
        self._error = error
        self._cost_usd = cost_usd
        self.received_texts: list[str] = []

    def extract_invoice_fields(
        self, invoice_text: str, on_attempt: AttemptListener | None = None
    ) -> ExtractionResult:
        self.received_texts.append(invoice_text)
        if self._error is not None:
            for failed_attempt in self._error.attempts:
                if on_attempt is not None:
                    on_attempt(failed_attempt)
            raise self._error
        attempt = ExtractionAttempt(
            attempt_number=1,
            outcome=AttemptOutcome.SUCCESS,
            input_tokens=1500,
            output_tokens=500,
            cost_usd=self._cost_usd,
            duration_ms=1,
        )
        if on_attempt is not None:
            on_attempt(attempt)
        return ExtractionResult(
            extracted=self._extracted,
            record=ExtractionRecord(
                llm_model=FAKE_MODEL,
                prompt_version=FAKE_PROMPT_VERSION,
                input_tokens=attempt.input_tokens,
                output_tokens=attempt.output_tokens,
                cost_usd=attempt.cost_usd,
                llm_raw_output=self._extracted.model_dump(mode="json"),
            ),
            attempts=[attempt],
        )
