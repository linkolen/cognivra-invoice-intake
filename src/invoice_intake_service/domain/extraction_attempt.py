from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class AttemptOutcome(StrEnum):
    SUCCESS = "success"
    RETRYABLE_ERROR = "retryable_error"
    FATAL_ERROR = "fatal_error"


class ExtractionAttempt(BaseModel):
    """One LLM call, successful or not. Stored as one `extraction_attempts` row."""

    model_config = ConfigDict(frozen=True)

    attempt_number: int
    outcome: AttemptOutcome
    error_type: str | None = None
    error_message: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    duration_ms: int = 0
