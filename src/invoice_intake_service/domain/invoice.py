import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from invoice_intake_service.domain.rejection_reasons import RejectionReason


class InvoiceStatus(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class LineItem(BaseModel):
    """One printed invoice line, values exactly as extracted. Discounts have a negative amount."""

    model_config = ConfigDict(frozen=True)

    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class ExtractedInvoice(BaseModel):
    """Fields as written on the invoice. Any field is null when absent.

    The extractor never computes or corrects values; `invoice_date_iso_candidate`
    may hold an impossible date such as `2026-02-31`.
    """

    model_config = ConfigDict(frozen=True)

    supplier_name: str | None = None
    invoice_number: str | None = None
    invoice_date_as_written: str | None = None
    invoice_date_iso_candidate: str | None = None
    currency: str | None = None
    total: Decimal | None = None
    tax_amount: Decimal | None = None
    line_items: list[LineItem] = Field(default_factory=list)


class ValidatedInvoice(BaseModel):
    """An extracted invoice plus the validator's verdict. The extracted values are untouched."""

    model_config = ConfigDict(frozen=True)

    extracted: ExtractedInvoice
    status: InvoiceStatus
    rejection_reasons: list[RejectionReason] = Field(default_factory=list)
    invoice_date: date | None = None


class ExtractionRecord(BaseModel):
    """How the fields were obtained: model, prompt, usage, cost and the verbatim LLM output."""

    model_config = ConfigDict(frozen=True)

    llm_model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal
    llm_raw_output: dict[str, Any]


class NewInvoice(BaseModel):
    """Everything needed to store one processed invoice."""

    model_config = ConfigDict(frozen=True)

    source_filename: str | None
    raw_text: str
    validated: ValidatedInvoice
    extraction: ExtractionRecord


class Invoice(NewInvoice):
    """A stored invoice. Its line items are always in printed order (position 1..N)."""

    id: uuid.UUID
    created_at: datetime

    @property
    def line_items(self) -> list[LineItem]:
        return self.validated.extracted.line_items
