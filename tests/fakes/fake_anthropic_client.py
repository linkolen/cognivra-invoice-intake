"""A scripted stand-in for `anthropic.Anthropic`. No network, no API key.

Each call to `beta.messages.create` takes the next scripted outcome: either a real SDK
`BetaMessage` to return, or a real SDK exception to raise.
"""

import json
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2
from anthropic.types.beta import BetaMessage

API_URL = "https://api.anthropic.com/v1/messages"

VALID_REPLY: dict[str, Any] = {
    "supplier_name": "Acme Supplies Ltd",
    "invoice_number": "A-100",
    "invoice_date_as_written": "05/03/2026",
    "invoice_date_iso_candidate": "2026-03-05",
    "currency": "EUR",
    "total": "165.00",
    "tax_amount": "15.00",
    "line_items": [
        {"description": "Widget", "quantity": "2", "unit_price": "50.00", "amount": "100.00"},
        {"description": "Discount", "quantity": "1", "unit_price": "-5.00", "amount": "-5.00"},
    ],
}


def build_message(
    reply_text: str | None = None,
    stop_reason: str = "end_turn",
    input_tokens: int = 1500,
    output_tokens: int = 500,
    model: str = "claude-sonnet-5-5",
) -> BetaMessage:
    text = json.dumps(VALID_REPLY) if reply_text is None else reply_text
    return BetaMessage.model_validate(
        {
            "id": "msg_fake",
            "type": "message",
            "role": "assistant",
            "model": model,
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
            "content": [] if stop_reason == "refusal" else [{"type": "text", "text": text}],
        }
    )


def _http_response(status_code: int, headers: dict[str, str] | None = None) -> httpx2.Response:
    return httpx2.Response(
        status_code, headers=headers or {}, request=httpx2.Request("POST", API_URL)
    )


def build_status_error(
    error_class: type[anthropic.APIStatusError],
    status_code: int,
    retry_after: str | None = None,
) -> anthropic.APIStatusError:
    headers = {"retry-after": retry_after} if retry_after is not None else None
    return error_class(
        f"fake {status_code}", response=_http_response(status_code, headers), body=None
    )


def build_connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(request=httpx2.Request("POST", API_URL))


def build_timeout_error() -> anthropic.APITimeoutError:
    return anthropic.APITimeoutError(request=httpx2.Request("POST", API_URL))


class FakeAnthropicClient:
    def __init__(self, outcomes: list[BetaMessage | Exception]) -> None:
        self._outcomes = list(outcomes)
        self.requests: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **request: Any) -> BetaMessage:
        self.requests.append(request)
        if not self._outcomes:
            raise AssertionError("FakeAnthropicClient called more times than scripted")
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
