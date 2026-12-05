"""One test (or parametrized case) per row of the retry table, run through the real extractor
with a scripted fake client. No real LLM calls; sleeps are recorded, not slept."""

from decimal import Decimal

import anthropic
import pytest

from invoice_intake_service.extraction.claude_invoice_extractor import (
    INITIAL_MAX_OUTPUT_TOKENS,
    ClaudeInvoiceExtractor,
)
from invoice_intake_service.extraction.invoice_extractor import (
    AttemptOutcome,
    ExtractionFailedError,
    ExtractionUnavailableError,
)
from invoice_intake_service.extraction.llm_retry_policy import (
    RetrySettings,
    compute_backoff_seconds,
)
from invoice_intake_service.settings import Settings
from tests.fakes.fake_anthropic_client import (
    FakeAnthropicClient,
    build_connection_error,
    build_message,
    build_status_error,
    build_timeout_error,
)


def make_settings(**overrides: object) -> Settings:
    return Settings(
        anthropic_api_key="fake-key",
        database_url="postgresql+psycopg://user:pass@localhost/db",
        **overrides,
    )


class RecordedSleeps(list[float]):
    def __call__(self, seconds: float) -> None:
        self.append(seconds)


def make_extractor(
    outcomes: list, **settings_overrides: object
) -> tuple[ClaudeInvoiceExtractor, FakeAnthropicClient, RecordedSleeps]:
    client = FakeAnthropicClient(outcomes)
    sleeps = RecordedSleeps()
    extractor = ClaudeInvoiceExtractor(client, make_settings(**settings_overrides), sleep=sleeps)  # type: ignore[arg-type]
    return extractor, client, sleeps


RETRYABLE_ERRORS = {
    "connection": build_connection_error,
    "timeout": build_timeout_error,
    "rate_limit_429": lambda: build_status_error(anthropic.RateLimitError, 429),
    "internal_500": lambda: build_status_error(anthropic.InternalServerError, 500),
    "service_unavailable_503": lambda: build_status_error(anthropic.ServiceUnavailableError, 503),
    "overloaded_529": lambda: build_status_error(anthropic.OverloadedError, 529),
}

FATAL_ERRORS = {
    "bad_request_400": lambda: build_status_error(anthropic.BadRequestError, 400),
    "authentication_401": lambda: build_status_error(anthropic.AuthenticationError, 401),
    "permission_denied_403": lambda: build_status_error(anthropic.PermissionDeniedError, 403),
    "not_found_404": lambda: build_status_error(anthropic.NotFoundError, 404),
    "unprocessable_422": lambda: build_status_error(anthropic.UnprocessableEntityError, 422),
}


# Happy path


def test_first_attempt_success_makes_one_call_and_no_sleep() -> None:
    extractor, client, sleeps = make_extractor([build_message()])

    result = extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 1
    assert sleeps == []
    assert [attempt.outcome for attempt in result.attempts] == [AttemptOutcome.SUCCESS]
    assert result.extracted.total == Decimal("165.00")


# Retryable rows: transient network, 429, 5xx/529


@pytest.mark.parametrize("make_error", RETRYABLE_ERRORS.values(), ids=RETRYABLE_ERRORS.keys())
def test_retryable_error_is_retried_then_succeeds(make_error) -> None:
    extractor, client, sleeps = make_extractor([make_error(), build_message()])

    result = extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 2
    assert len(sleeps) == 1
    assert [attempt.outcome for attempt in result.attempts] == [
        AttemptOutcome.RETRYABLE_ERROR,
        AttemptOutcome.SUCCESS,
    ]
    assert result.attempts[0].error_type == type(make_error()).__name__


@pytest.mark.parametrize("make_error", RETRYABLE_ERRORS.values(), ids=RETRYABLE_ERRORS.keys())
def test_retryable_errors_exhaust_max_attempts_then_raise_unavailable(make_error) -> None:
    extractor, client, sleeps = make_extractor([make_error(), make_error(), make_error()])

    with pytest.raises(ExtractionUnavailableError) as raised:
        extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 3  # LLM_MAX_ATTEMPTS
    assert len(sleeps) == 2  # no sleep after the last attempt
    assert [attempt.attempt_number for attempt in raised.value.attempts] == [1, 2, 3]
    assert {attempt.outcome for attempt in raised.value.attempts} == {
        AttemptOutcome.RETRYABLE_ERROR
    }


def test_max_attempts_comes_from_settings() -> None:
    errors = [build_connection_error() for _ in range(5)]
    extractor, client, _ = make_extractor(errors, llm_max_attempts=5)

    with pytest.raises(ExtractionUnavailableError):
        extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 5


# retry-after


def test_retry_after_header_takes_precedence_over_backoff() -> None:
    rate_limited = build_status_error(anthropic.RateLimitError, 429, retry_after="7")
    extractor, _, sleeps = make_extractor([rate_limited, build_message()])

    extractor.extract_invoice_fields("invoice text")

    assert sleeps == [7.0]


def test_unusable_retry_after_falls_back_to_backoff() -> None:
    rate_limited = build_status_error(anthropic.RateLimitError, 429, retry_after="soon")
    extractor, _, sleeps = make_extractor([rate_limited, build_message()])

    extractor.extract_invoice_fields("invoice text")

    assert len(sleeps) == 1
    assert 0 <= sleeps[0] <= 1  # first backoff ceiling is the 1 s base delay


def test_exhaustion_carries_the_last_retry_after_for_the_503_response() -> None:
    errors = [build_status_error(anthropic.RateLimitError, 429, retry_after="3") for _ in range(3)]
    extractor, _, _ = make_extractor(errors)

    with pytest.raises(ExtractionUnavailableError) as raised:
        extractor.extract_invoice_fields("invoice text")

    assert raised.value.retry_after_seconds == 3.0


def test_exhaustion_without_retry_after_suggests_the_max_backoff_delay() -> None:
    errors = [build_connection_error() for _ in range(3)]
    extractor, _, _ = make_extractor(errors, llm_retry_max_delay_seconds=8)

    with pytest.raises(ExtractionUnavailableError) as raised:
        extractor.extract_invoice_fields("invoice text")

    assert raised.value.retry_after_seconds == 8


# max_tokens: retry once with doubled max_tokens


def test_truncated_output_is_retried_once_with_doubled_max_tokens() -> None:
    truncated = build_message(stop_reason="max_tokens", reply_text='{"supplier_na')
    extractor, client, _ = make_extractor([truncated, build_message()])

    result = extractor.extract_invoice_fields("invoice text")

    assert [request["max_tokens"] for request in client.requests] == [
        INITIAL_MAX_OUTPUT_TOKENS,
        INITIAL_MAX_OUTPUT_TOKENS * 2,
    ]
    assert result.attempts[0].error_type == "TruncatedOutputError"


def test_second_truncation_is_fatal() -> None:
    truncated = build_message(stop_reason="max_tokens", reply_text="{")
    extractor, client, _ = make_extractor([truncated, truncated, build_message()])

    with pytest.raises(ExtractionFailedError) as raised:
        extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 2
    assert [attempt.outcome for attempt in raised.value.attempts] == [
        AttemptOutcome.RETRYABLE_ERROR,
        AttemptOutcome.FATAL_ERROR,
    ]


def test_truncated_attempt_tokens_count_toward_cost() -> None:
    truncated = build_message(stop_reason="max_tokens", input_tokens=1000, output_tokens=4096)
    extractor, _, _ = make_extractor([truncated, build_message()])

    result = extractor.extract_invoice_fields("invoice text")

    assert result.record.input_tokens == 1000 + 1500
    assert result.record.output_tokens == 4096 + 500
    # (2500 * $2 + 4596 * $10) / 1M
    assert result.record.cost_usd == Decimal("0.050960")
    assert result.record.cost_usd == sum(attempt.cost_usd for attempt in result.attempts)


# Structured output fails validation: retry


@pytest.mark.parametrize(
    "reply_text",
    [
        "not json at all",
        '{"supplier_name": "Acme"}',  # keys missing
        '{"supplier_name": "Acme", "invoice_number": null, "invoice_date_as_written": null,'
        ' "invoice_date_iso_candidate": null, "currency": null, "total": "1,234.56",'
        ' "tax_amount": null, "line_items": []}',  # not a plain decimal string
    ],
    ids=["not_json", "missing_keys", "bad_decimal_string"],
)
def test_malformed_output_is_retried(reply_text: str) -> None:
    extractor, client, _ = make_extractor([build_message(reply_text=reply_text), build_message()])

    result = extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 2
    assert result.attempts[0].error_type == "MalformedOutputError"
    assert result.attempts[0].outcome is AttemptOutcome.RETRYABLE_ERROR


def test_malformed_output_error_message_does_not_leak_invoice_values() -> None:
    reply_text = (
        '{"supplier_name": "Confidential Supplier", "invoice_number": null,'
        ' "invoice_date_as_written": null, "invoice_date_iso_candidate": null,'
        ' "currency": null, "total": "9,999.99", "tax_amount": null, "line_items": []}'
    )
    extractor, _, _ = make_extractor([build_message(reply_text=reply_text), build_message()])

    result = extractor.extract_invoice_fields("invoice text")

    message = result.attempts[0].error_message or ""
    assert "total" in message
    assert "9,999.99" not in message
    assert "Confidential" not in message


# Refusal after server-side fallback: no retry


def test_refusal_is_fatal_and_still_billed() -> None:
    refusal = build_message(stop_reason="refusal", input_tokens=1500, output_tokens=10)
    extractor, client, sleeps = make_extractor([refusal, build_message()])

    with pytest.raises(ExtractionFailedError) as raised:
        extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 1
    assert sleeps == []
    attempt = raised.value.attempts[0]
    assert attempt.outcome is AttemptOutcome.FATAL_ERROR
    assert attempt.error_type == "RefusalError"
    assert attempt.cost_usd == Decimal("0.003100")


# 400 / 401 / 403 / 404 (and other 4xx): fail fast


@pytest.mark.parametrize("make_error", FATAL_ERRORS.values(), ids=FATAL_ERRORS.keys())
def test_client_errors_fail_fast_without_retry(make_error) -> None:
    extractor, client, sleeps = make_extractor([make_error(), build_message()])

    with pytest.raises(ExtractionFailedError) as raised:
        extractor.extract_invoice_fields("invoice text")

    assert len(client.requests) == 1
    assert sleeps == []
    assert [attempt.outcome for attempt in raised.value.attempts] == [AttemptOutcome.FATAL_ERROR]


# Every attempt is recorded


def test_every_attempt_is_recorded_in_order() -> None:
    outcomes = [
        build_connection_error(),
        build_message(reply_text="garbage"),
        build_message(),
    ]
    extractor, _, _ = make_extractor(outcomes)

    result = extractor.extract_invoice_fields("invoice text")

    assert [
        (attempt.attempt_number, attempt.outcome, attempt.error_type) for attempt in result.attempts
    ] == [
        (1, AttemptOutcome.RETRYABLE_ERROR, "APIConnectionError"),
        (2, AttemptOutcome.RETRYABLE_ERROR, "MalformedOutputError"),
        (3, AttemptOutcome.SUCCESS, None),
    ]
    assert all(attempt.duration_ms >= 0 for attempt in result.attempts)


def test_unexpected_exceptions_propagate_unchanged() -> None:
    extractor, _, _ = make_extractor([ValueError("bug in our code")])

    with pytest.raises(ValueError, match="bug in our code"):
        extractor.extract_invoice_fields("invoice text")


# Backoff


RETRY_SETTINGS = RetrySettings(max_attempts=3, base_delay_seconds=1, max_delay_seconds=8)


@pytest.mark.parametrize(
    ("failed_attempt_number", "expected_ceiling"),
    [(1, 1), (2, 2), (3, 4), (4, 8), (5, 8), (10, 8)],
)
def test_backoff_ceiling_doubles_and_is_capped(
    failed_attempt_number: int, expected_ceiling: float
) -> None:
    assert compute_backoff_seconds(failed_attempt_number, RETRY_SETTINGS, 1.0) == expected_ceiling


def test_backoff_uses_full_jitter() -> None:
    assert compute_backoff_seconds(3, RETRY_SETTINGS, 0.0) == 0
    assert compute_backoff_seconds(3, RETRY_SETTINGS, 0.25) == 1.0


def test_backoff_delays_come_from_settings() -> None:
    errors = [build_connection_error(), build_connection_error(), build_connection_error()]
    extractor, _, sleeps = make_extractor(
        errors, llm_retry_base_delay_seconds=2, llm_retry_max_delay_seconds=3
    )

    with pytest.raises(ExtractionUnavailableError):
        extractor.extract_invoice_fields("invoice text")

    assert len(sleeps) == 2
    assert 0 <= sleeps[0] <= 2
    assert 0 <= sleeps[1] <= 3  # 4 capped to 3


def test_each_attempt_is_reported_as_it_happens() -> None:
    events: list[str] = []
    client = FakeAnthropicClient([build_connection_error(), build_message()])
    original_create = client.beta.messages.create

    def create(**request: object) -> object:
        events.append("call")
        return original_create(**request)

    client.beta.messages.create = create
    extractor = ClaudeInvoiceExtractor(client, make_settings(), sleep=lambda _: None)  # type: ignore[arg-type]

    extractor.extract_invoice_fields(
        "invoice text", on_attempt=lambda attempt: events.append(f"attempt {attempt.outcome}")
    )

    assert events == ["call", "attempt retryable_error", "call", "attempt success"]
