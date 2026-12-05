"""Invoice extraction with Claude through the Anthropic SDK.

Why `beta.messages.create` and not `messages.parse` (approved spec change, see NOTES.md):
`parse()` validates the reply inside the SDK and, on a truncated reply, raises a bare
ValidationError that drops `stop_reason` and `usage`. We need both to apply the retry table
(double `max_tokens` on truncation) and to bill every attempt. So the request carries the same
schema constraint `parse()` would send (`output_config.format` built with the SDK's public
`transform_schema`), and the reply is validated here.

The beta endpoint is required for the server-side refusal fallback (`fallbacks="default"`).
"""

import time
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any

import anthropic
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from invoice_intake_service.domain.invoice import ExtractedInvoice, ExtractionRecord
from invoice_intake_service.extraction.extraction_prompt import (
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    build_user_message,
)
from invoice_intake_service.extraction.invoice_extractor import (
    AttemptListener,
    ExtractionResult,
    MalformedOutputError,
    RefusalError,
    TruncatedOutputError,
)
from invoice_intake_service.extraction.llm_retry_policy import (
    AttemptSuccess,
    RetrySettings,
    run_with_retries,
)
from invoice_intake_service.settings import Settings

SERVER_SIDE_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Typical output is about 0.5k tokens. Truncation doubles this once (retry policy).
INITIAL_MAX_OUTPUT_TOKENS = 4096
TOKENS_PER_MILLION = Decimal(1_000_000)
COST_QUANTUM = Decimal("0.000001")  # matches invoices.cost_usd numeric(10,6)

DecimalString = Annotated[str, StringConstraints(pattern=r"^-?[0-9]+(\.[0-9]+)?$")]


class _LlmLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str | None
    quantity: DecimalString | None
    unit_price: DecimalString | None
    amount: DecimalString | None


class _LlmInvoiceOutput(BaseModel):
    """The JSON schema the model must follow. Every key is required; numbers are strings."""

    model_config = ConfigDict(extra="forbid")

    supplier_name: str | None
    invoice_number: str | None
    invoice_date_as_written: str | None
    invoice_date_iso_candidate: str | None
    currency: str | None
    total: DecimalString | None
    tax_amount: DecimalString | None
    line_items: list[_LlmLineItem]


OUTPUT_FORMAT = {"type": "json_schema", "schema": anthropic.transform_schema(_LlmInvoiceOutput)}


class _AttemptReply(BaseModel):
    extracted: ExtractedInvoice
    llm_raw_output: dict[str, Any]
    llm_model: str
    input_tokens: int
    output_tokens: int


class ClaudeInvoiceExtractor:
    def __init__(
        self,
        client: anthropic.Anthropic,
        settings: Settings,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._settings = settings
        self._sleep = sleep
        self._retry_settings = RetrySettings(
            max_attempts=settings.llm_max_attempts,
            base_delay_seconds=settings.llm_retry_base_delay_seconds,
            max_delay_seconds=settings.llm_retry_max_delay_seconds,
        )

    def extract_invoice_fields(
        self, invoice_text: str, on_attempt: AttemptListener | None = None
    ) -> ExtractionResult:
        def request_attempt(max_tokens: int) -> AttemptSuccess[_AttemptReply]:
            reply = self._request_extraction(invoice_text, max_tokens)
            return AttemptSuccess(reply, reply.input_tokens, reply.output_tokens)

        run = run_with_retries(
            request_attempt,
            initial_max_tokens=INITIAL_MAX_OUTPUT_TOKENS,
            settings=self._retry_settings,
            cost_of=self._cost_usd,
            sleep=self._sleep,
            on_attempt=on_attempt,
        )
        attempts = run.attempts
        return ExtractionResult(
            extracted=run.reply.extracted,
            # Failed attempts count toward the cost of the document.
            record=ExtractionRecord(
                llm_model=run.reply.llm_model,
                prompt_version=PROMPT_VERSION,
                input_tokens=sum(attempt.input_tokens for attempt in attempts),
                output_tokens=sum(attempt.output_tokens for attempt in attempts),
                cost_usd=sum((attempt.cost_usd for attempt in attempts), Decimal(0)),
                llm_raw_output=run.reply.llm_raw_output,
            ),
            attempts=attempts,
        )

    def _request_extraction(self, invoice_text: str, max_tokens: int) -> _AttemptReply:
        """One API call. Raises SDK errors as they are, or an `LlmReplyError` subclass."""
        response = self._client.beta.messages.create(
            model=self._settings.llm_model,
            max_tokens=max_tokens,
            system=[
                {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
            ],
            messages=[{"role": "user", "content": build_user_message(invoice_text)}],
            output_config={"effort": self._settings.llm_effort, "format": OUTPUT_FORMAT},
            fallbacks="default",
            betas=[SERVER_SIDE_FALLBACK_BETA],
            timeout=self._settings.llm_request_timeout_seconds,
        )
        usage = response.usage
        # Cached input is billed here at the full input price: an upper bound, never an undercount.
        input_tokens = (
            usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0)
        )
        output_tokens = usage.output_tokens

        if response.stop_reason == "refusal":
            raise RefusalError("The model refused the request.", input_tokens, output_tokens)
        if response.stop_reason == "max_tokens":
            raise TruncatedOutputError(
                f"Output truncated at max_tokens={max_tokens}.", input_tokens, output_tokens
            )

        reply_text = "".join(block.text for block in response.content if block.type == "text")
        try:
            llm_output = _LlmInvoiceOutput.model_validate_json(reply_text)
        except ValidationError as error:
            raise MalformedOutputError(
                _describe_validation_error(error), input_tokens, output_tokens
            ) from None

        return _AttemptReply(
            extracted=ExtractedInvoice.model_validate(llm_output.model_dump()),
            # The whole API message, with the model's JSON text inside it byte for byte.
            llm_raw_output=response.to_dict(),
            # The model that actually answered, which differs if the server-side fallback ran.
            llm_model=response.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    def _cost_usd(self, input_tokens: int, output_tokens: int) -> Decimal:
        cost = (
            input_tokens * self._settings.llm_input_price_per_million_usd
            + output_tokens * self._settings.llm_output_price_per_million_usd
        ) / TOKENS_PER_MILLION
        return cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def _describe_validation_error(error: ValidationError) -> str:
    """Field paths and error types only. Never the values, which are invoice content."""
    problems = [
        f"{'.'.join(str(part) for part in detail['loc']) or '<root>'}: {detail['type']}"
        for detail in error.errors()
    ]
    return f"Output failed schema validation ({len(problems)}): " + "; ".join(problems[:10])


def create_claude_invoice_extractor(settings: Settings) -> ClaudeInvoiceExtractor:
    # SDK retries are off: our retry policy counts and logs every attempt itself.
    client = anthropic.Anthropic(
        api_key=settings.anthropic_api_key.get_secret_value(),
        max_retries=0,
        timeout=settings.llm_request_timeout_seconds,
    )
    return ClaudeInvoiceExtractor(client, settings)
