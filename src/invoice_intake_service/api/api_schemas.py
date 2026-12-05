"""Request and response models: the public contract, published at /docs.

Field names match `expected.json` so the evaluator can compare them 1:1. Decimals are JSON
strings, exactly as stored, so precision is never lost to float.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from invoice_intake_service.domain.invoice import Invoice


class InvoiceIntakeRequest(BaseModel):
    invoice_text: str
    source_filename: str | None = None


class RejectionReasonResponse(BaseModel):
    code: str
    message: str
    detail: dict[str, str | None]


class LineItemResponse(BaseModel):
    position: int
    description: str | None
    quantity: str | None
    unit_price: str | None
    amount: str | None


class InvoiceResponse(BaseModel):
    invoice_id: uuid.UUID
    status: Literal["accepted", "rejected"]
    rejection_reasons: list[RejectionReasonResponse]
    supplier_name: str | None
    invoice_number: str | None
    invoice_date: date | None
    invoice_date_as_written: str | None
    currency: str | None
    total: str | None
    tax_amount: str | None
    line_items: list[LineItemResponse]
    llm_model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: str
    created_at: datetime

    @classmethod
    def from_invoice(cls, invoice: Invoice) -> "InvoiceResponse":
        validated = invoice.validated
        extracted = validated.extracted
        extraction = invoice.extraction
        return cls(
            invoice_id=invoice.id,
            status=validated.status.value,
            rejection_reasons=[
                RejectionReasonResponse(
                    code=reason.code.value, message=reason.message, detail=reason.detail
                )
                for reason in validated.rejection_reasons
            ],
            supplier_name=extracted.supplier_name,
            invoice_number=extracted.invoice_number,
            invoice_date=validated.invoice_date,
            invoice_date_as_written=extracted.invoice_date_as_written,
            currency=extracted.currency,
            total=_decimal_as_string(extracted.total),
            tax_amount=_decimal_as_string(extracted.tax_amount),
            line_items=[
                LineItemResponse(
                    position=position,
                    description=line_item.description,
                    quantity=_decimal_as_string(line_item.quantity),
                    unit_price=_decimal_as_string(line_item.unit_price),
                    amount=_decimal_as_string(line_item.amount),
                )
                for position, line_item in enumerate(invoice.line_items, start=1)
            ],
            llm_model=extraction.llm_model,
            prompt_version=extraction.prompt_version,
            input_tokens=extraction.input_tokens,
            output_tokens=extraction.output_tokens,
            cost_usd=str(extraction.cost_usd),
            created_at=invoice.created_at,
        )


class ErrorResponse(BaseModel):
    """Error body until the RFC 7807 handler lands in M7."""

    detail: str
    request_id: uuid.UUID


def _decimal_as_string(value: Decimal | None) -> str | None:
    return None if value is None else str(value)
