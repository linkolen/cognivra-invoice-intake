"""The Claude extractor's request and reply handling. The real SDK client is used with a local
mock HTTP transport, so the outgoing request is checked as the SDK actually sends it.
No network and no real API key."""

import json
from decimal import Decimal
from typing import Any

import anthropic
import httpx2

from invoice_intake_service.extraction.claude_invoice_extractor import (
    INITIAL_MAX_OUTPUT_TOKENS,
    SERVER_SIDE_FALLBACK_BETA,
    ClaudeInvoiceExtractor,
    create_claude_invoice_extractor,
)
from invoice_intake_service.extraction.extraction_prompt import PROMPT_VERSION, SYSTEM_PROMPT
from invoice_intake_service.settings import Settings
from tests.fakes.fake_anthropic_client import VALID_REPLY, FakeAnthropicClient, build_message

FAKE_API_KEY = "fake-key-never-sent-anywhere"


def make_settings(**overrides: object) -> Settings:
    return Settings(
        anthropic_api_key=FAKE_API_KEY,
        database_url="postgresql+psycopg://user:pass@localhost/db",
        **overrides,
    )


def run_through_sdk(invoice_text: str) -> tuple[httpx2.Request, Any]:
    captured: list[httpx2.Request] = []

    def handle_request(request: httpx2.Request) -> httpx2.Response:
        captured.append(request)
        return httpx2.Response(200, json=build_message().to_dict())

    client = anthropic.Anthropic(
        api_key=FAKE_API_KEY,
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handle_request)),
    )
    result = ClaudeInvoiceExtractor(client, make_settings()).extract_invoice_fields(invoice_text)
    return captured[0], result


def test_request_as_sent_by_the_sdk() -> None:
    request, _ = run_through_sdk("Invoice No: X-1")
    body = json.loads(request.content)

    assert request.url.path == "/v1/messages"
    assert request.headers["anthropic-beta"] == SERVER_SIDE_FALLBACK_BETA
    assert body["model"] == "claude-sonnet-5-5"
    assert body["max_tokens"] == INITIAL_MAX_OUTPUT_TOKENS
    assert body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["system"] == [
        {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
    ]
    assert body["messages"] == [
        {"role": "user", "content": "<invoice_text>\nInvoice No: X-1\n</invoice_text>"}
    ]


def test_output_schema_requires_every_field_and_uses_string_numbers() -> None:
    request, _ = run_through_sdk("text")
    schema = json.loads(request.content)["output_config"]["format"]["schema"]

    assert set(schema["required"]) == set(VALID_REPLY)
    assert schema["additionalProperties"] is False
    total_types = {option["type"] for option in schema["properties"]["total"]["anyOf"]}
    assert total_types == {"string", "null"}


def test_model_and_effort_come_from_settings() -> None:
    client = FakeAnthropicClient([build_message()])
    settings = make_settings(llm_model="claude-haiku-5-5", llm_effort="medium")

    ClaudeInvoiceExtractor(client, settings).extract_invoice_fields("text")  # type: ignore[arg-type]

    assert client.requests[0]["model"] == "claude-haiku-5-5"
    assert client.requests[0]["output_config"]["effort"] == "medium"
    assert client.requests[0]["timeout"] == settings.llm_request_timeout_seconds


def test_reply_converts_to_exact_decimals() -> None:
    _, result = run_through_sdk("text")
    extracted = result.extracted

    assert str(extracted.total) == "165.00"
    assert str(extracted.line_items[1].amount) == "-5.00"
    assert extracted.invoice_date_iso_candidate == "2026-03-05"


def test_record_keeps_model_prompt_version_usage_and_raw_reply() -> None:
    client = FakeAnthropicClient([build_message(model="claude-fallback-model")])

    result = ClaudeInvoiceExtractor(client, make_settings()).extract_invoice_fields("text")  # type: ignore[arg-type]

    record = result.record
    assert record.llm_model == "claude-fallback-model"  # the model that actually answered
    assert record.prompt_version == PROMPT_VERSION
    assert (record.input_tokens, record.output_tokens) == (1500, 500)
    assert record.cost_usd == Decimal("0.008000")
    reply_text = record.llm_raw_output["content"][0]["text"]
    assert json.loads(reply_text) == VALID_REPLY  # the model's JSON, verbatim inside the message


def test_cost_uses_configured_prices_and_six_decimals() -> None:
    client = FakeAnthropicClient([build_message(input_tokens=1, output_tokens=1)])
    settings = make_settings(
        llm_input_price_per_million_usd=Decimal("0.3333333"),
        llm_output_price_per_million_usd=Decimal("1"),
    )

    result = ClaudeInvoiceExtractor(client, settings).extract_invoice_fields("text")  # type: ignore[arg-type]

    assert result.record.cost_usd == Decimal("0.000001")  # 0.0000013333 rounded to 6 places


def test_factory_turns_off_sdk_retries() -> None:
    extractor = create_claude_invoice_extractor(make_settings())

    client = extractor._client
    assert client.max_retries == 0
    assert client.timeout == 60
