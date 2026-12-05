from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LlmEffort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    """Every environment variable the service reads, in one typed place.

    Secrets are `SecretStr` so they never appear in reprs or logs.
    """

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore")

    anthropic_api_key: SecretStr
    database_url: SecretStr
    postgres_password: SecretStr | None = None
    test_database_url: SecretStr | None = None
    intake_api_base_url: str | None = None

    llm_model: str = "claude-sonnet-5-5"
    llm_effort: LlmEffort = "low"
    llm_max_attempts: int = Field(default=3, ge=1)
    llm_retry_base_delay_seconds: float = Field(default=1.0, ge=0)
    llm_retry_max_delay_seconds: float = Field(default=8.0, ge=0)
    llm_request_timeout_seconds: float = Field(default=60.0, gt=0)
    llm_input_price_per_million_usd: Decimal = Decimal("2.00")
    llm_output_price_per_million_usd: Decimal = Decimal("10.00")

    max_invoice_text_bytes: int = Field(default=51200, gt=0)


@lru_cache
def get_settings() -> Settings:
    """Load settings once, on first use, so importing the app needs no environment."""
    return Settings()
