from decimal import Decimal

import pytest
from pydantic import ValidationError

from invoice_intake_service.settings import Settings

FAKE_API_KEY = "fake-key-for-tests"
FAKE_DATABASE_URL = "postgresql+psycopg://user:fake-password@localhost:5432/db"


@pytest.fixture
def required_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_API_KEY)
    monkeypatch.setenv("DATABASE_URL", FAKE_DATABASE_URL)


def test_defaults_match_the_spec(required_environment: None) -> None:
    settings = Settings()

    assert settings.llm_model == "claude-sonnet-5-5"
    assert settings.llm_effort == "low"
    assert settings.llm_max_attempts == 3
    assert settings.llm_retry_base_delay_seconds == 1
    assert settings.llm_retry_max_delay_seconds == 8
    assert settings.llm_request_timeout_seconds == 60
    assert settings.llm_input_price_per_million_usd == Decimal("2.00")
    assert settings.llm_output_price_per_million_usd == Decimal("10.00")
    assert settings.max_invoice_text_bytes == 51200


def test_secrets_are_hidden_in_repr(required_environment: None) -> None:
    settings_repr = repr(Settings())

    assert FAKE_API_KEY not in settings_repr
    assert "fake-password" not in settings_repr


def test_missing_api_key_fails_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", FAKE_DATABASE_URL)

    with pytest.raises(ValidationError):
        Settings()


def test_effort_rejects_unknown_value(
    required_environment: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_EFFORT", "extreme")

    with pytest.raises(ValidationError):
        Settings()
