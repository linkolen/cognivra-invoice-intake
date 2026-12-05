"""The one place that decides whether an LLM call is retried, and how long to wait.

| Failure                                            | Decision                          |
|----------------------------------------------------|-----------------------------------|
| APIConnectionError, APITimeoutError                | retry                             |
| RateLimitError (429)                               | retry, honour `retry-after`       |
| InternalServerError (5xx, incl. 529 overloaded)    | retry                             |
| stop_reason == "max_tokens"                        | retry once with max_tokens doubled|
| reply fails schema validation                      | retry                             |
| stop_reason == "refusal" (after server fallback)   | fatal                             |
| any other API error (400, 401, 403, 404, other 4xx)| fatal                             |

Backoff is exponential with full jitter (base, factor 2, capped); a `retry-after` header wins.
SDK retries are off, so every attempt passes through here and is recorded.
"""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

import anthropic

from invoice_intake_service.extraction.invoice_extractor import (
    AttemptListener,
    AttemptOutcome,
    ExtractionAttempt,
    ExtractionFailedError,
    ExtractionUnavailableError,
    LlmReplyError,
    MalformedOutputError,
    TruncatedOutputError,
)

MAX_ERROR_MESSAGE_LENGTH = 500


class RetryDecision(StrEnum):
    RETRY = "retry"
    RETRY_WITH_DOUBLED_MAX_TOKENS = "retry_with_doubled_max_tokens"
    FATAL = "fatal"


@dataclass(frozen=True)
class RetrySettings:
    max_attempts: int
    base_delay_seconds: float
    max_delay_seconds: float


@dataclass(frozen=True)
class AttemptSuccess[ReplyT]:
    reply: ReplyT
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class RetryRunResult[ReplyT]:
    reply: ReplyT
    attempts: list[ExtractionAttempt]


def classify_failure(error: Exception, max_tokens_already_doubled: bool) -> RetryDecision:
    if isinstance(error, TruncatedOutputError):
        if max_tokens_already_doubled:
            return RetryDecision.FATAL
        return RetryDecision.RETRY_WITH_DOUBLED_MAX_TOKENS
    retryable = (
        anthropic.APIConnectionError,  # includes APITimeoutError
        anthropic.RateLimitError,
        anthropic.InternalServerError,  # every status >= 500, includes OverloadedError (529)
        MalformedOutputError,
    )
    if isinstance(error, retryable):
        return RetryDecision.RETRY
    return RetryDecision.FATAL


def read_retry_after_seconds(error: Exception) -> float | None:
    """The `retry-after` header in seconds, when the API sent a usable one."""
    if not isinstance(error, anthropic.APIStatusError):
        return None
    header_value = error.response.headers.get("retry-after")
    if header_value is None:
        return None
    try:
        seconds = float(header_value)
    except ValueError:
        return None  # an HTTP-date form is not used by the API; fall back to backoff
    return seconds if seconds >= 0 else None


def compute_backoff_seconds(
    failed_attempt_number: int, settings: RetrySettings, random_fraction: float
) -> float:
    """Full jitter: uniform in [0, min(max_delay, base * 2^(n-1))]."""
    ceiling = min(
        settings.max_delay_seconds,
        settings.base_delay_seconds * 2 ** (failed_attempt_number - 1),
    )
    return random_fraction * ceiling


def run_with_retries[ReplyT](
    request_attempt: Callable[[int], AttemptSuccess[ReplyT]],
    *,
    initial_max_tokens: int,
    settings: RetrySettings,
    cost_of: Callable[[int, int], Decimal],
    sleep: Callable[[float], None] = time.sleep,
    random_fraction: Callable[[], float] = random.random,
    clock: Callable[[], float] = time.monotonic,
    on_attempt: AttemptListener | None = None,
) -> RetryRunResult[ReplyT]:
    """Call `request_attempt(max_tokens)` until it succeeds or the policy gives up.

    Raises `ExtractionUnavailableError` when retryable failures exhaust `max_attempts`, and
    `ExtractionFailedError` on a fatal failure. Both carry every attempt made.
    Exceptions outside the table (bugs) propagate unchanged.
    """
    attempts: list[ExtractionAttempt] = []

    def record(attempt: ExtractionAttempt) -> None:
        attempts.append(attempt)
        if on_attempt is not None:
            on_attempt(attempt)

    max_tokens = initial_max_tokens
    max_tokens_doubled = False
    last_retry_after_seconds: float | None = None

    for attempt_number in range(1, settings.max_attempts + 1):
        started_at = clock()
        try:
            success = request_attempt(max_tokens)
        except (anthropic.AnthropicError, LlmReplyError) as error:
            duration_ms = int((clock() - started_at) * 1000)
            decision = classify_failure(error, max_tokens_doubled)
            input_tokens, output_tokens = _tokens_spent(error)
            record(
                ExtractionAttempt(
                    attempt_number=attempt_number,
                    outcome=AttemptOutcome.FATAL_ERROR
                    if decision is RetryDecision.FATAL
                    else AttemptOutcome.RETRYABLE_ERROR,
                    error_type=type(error).__name__,
                    error_message=str(error)[:MAX_ERROR_MESSAGE_LENGTH],
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    cost_usd=cost_of(input_tokens, output_tokens),
                    duration_ms=duration_ms,
                )
            )
            if decision is RetryDecision.FATAL:
                raise ExtractionFailedError(
                    f"LLM call failed without retry: {type(error).__name__}", attempts
                ) from error
            if decision is RetryDecision.RETRY_WITH_DOUBLED_MAX_TOKENS:
                max_tokens *= 2
                max_tokens_doubled = True

            retry_after_seconds = read_retry_after_seconds(error)
            if retry_after_seconds is not None:
                last_retry_after_seconds = retry_after_seconds
            if attempt_number < settings.max_attempts:
                sleep(
                    retry_after_seconds
                    if retry_after_seconds is not None
                    else compute_backoff_seconds(attempt_number, settings, random_fraction())
                )
            continue

        record(
            ExtractionAttempt(
                attempt_number=attempt_number,
                outcome=AttemptOutcome.SUCCESS,
                input_tokens=success.input_tokens,
                output_tokens=success.output_tokens,
                cost_usd=cost_of(success.input_tokens, success.output_tokens),
                duration_ms=int((clock() - started_at) * 1000),
            )
        )
        return RetryRunResult(reply=success.reply, attempts=attempts)

    raise ExtractionUnavailableError(
        f"LLM call failed after {settings.max_attempts} attempts.",
        attempts,
        # Tells the client when to try again: the API's own hint, else our longest backoff.
        retry_after_seconds=last_retry_after_seconds
        if last_retry_after_seconds is not None
        else settings.max_delay_seconds,
    )


def _tokens_spent(error: Exception) -> tuple[int, int]:
    if isinstance(error, LlmReplyError):
        return error.input_tokens, error.output_tokens
    return 0, 0
