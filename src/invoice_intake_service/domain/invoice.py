from datetime import date
from decimal import Decimal
from enum import StrEnum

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
