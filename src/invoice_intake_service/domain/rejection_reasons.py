from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class RejectionReasonCode(StrEnum):
    """Closed list of reasons an invoice can be rejected. Changing it changes the contract."""

    MISSING_SUPPLIER_NAME = "MISSING_SUPPLIER_NAME"
    MISSING_INVOICE_NUMBER = "MISSING_INVOICE_NUMBER"
    MISSING_INVOICE_DATE = "MISSING_INVOICE_DATE"
    INVALID_INVOICE_DATE = "INVALID_INVOICE_DATE"
    MISSING_CURRENCY = "MISSING_CURRENCY"
    INVALID_CURRENCY_CODE = "INVALID_CURRENCY_CODE"
    MISSING_TOTAL = "MISSING_TOTAL"
    MISSING_LINE_ITEM_AMOUNT = "MISSING_LINE_ITEM_AMOUNT"
    TOTALS_MISMATCH = "TOTALS_MISMATCH"


REJECTION_REASON_MESSAGES: dict[RejectionReasonCode, str] = {
    RejectionReasonCode.MISSING_SUPPLIER_NAME: "Required field missing: supplier name.",
    RejectionReasonCode.MISSING_INVOICE_NUMBER: "Required field missing: invoice number.",
    RejectionReasonCode.MISSING_INVOICE_DATE: "Required field missing: invoice date.",
    RejectionReasonCode.INVALID_INVOICE_DATE: "Invoice date is not a valid date.",
    RejectionReasonCode.MISSING_CURRENCY: "Required field missing: currency.",
    RejectionReasonCode.INVALID_CURRENCY_CODE: "Currency is not a valid ISO 4217 code.",
    RejectionReasonCode.MISSING_TOTAL: "Required field missing: total.",
    RejectionReasonCode.MISSING_LINE_ITEM_AMOUNT: "A line item has no amount.",
    RejectionReasonCode.TOTALS_MISMATCH: "Line items plus tax do not add up to the stated total.",
}


class RejectionReason(BaseModel):
    """One failed rule, with the evidence that made it fail in `detail`."""

    model_config = ConfigDict(frozen=True)

    code: RejectionReasonCode
    message: str
    detail: dict[str, str | None] = Field(default_factory=dict)

    @classmethod
    def for_code(
        cls, code: RejectionReasonCode, detail: dict[str, str | None] | None = None
    ) -> "RejectionReason":
        return cls(code=code, message=REJECTION_REASON_MESSAGES[code], detail=detail or {})
