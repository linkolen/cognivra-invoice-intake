"""Deterministic business rules. They read the extracted invoice and never change it.

Each `_check_*` function implements exactly one row of the rejection-reason table in the spec
and returns a `RejectionReason` when its rule fails, or `None` when it passes.
"""

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal

from invoice_intake_service.domain.invoice import (
    ExtractedInvoice,
    InvoiceStatus,
    ValidatedInvoice,
)
from invoice_intake_service.domain.rejection_reasons import RejectionReason, RejectionReasonCode

ISO_4217_CODE_PATTERN = re.compile(r"[A-Z]{3}")
TOTALS_TOLERANCE = Decimal("0.01")


def _is_null_or_blank(value: str | None) -> bool:
    return value is None or value.strip() == ""


def _parse_iso_date(candidate: str | None) -> date | None:
    if candidate is None:
        return None
    try:
        return date.fromisoformat(candidate)
    except ValueError:
        return None


def _check_supplier_name(extracted: ExtractedInvoice) -> RejectionReason | None:
    if _is_null_or_blank(extracted.supplier_name):
        return RejectionReason.for_code(RejectionReasonCode.MISSING_SUPPLIER_NAME)
    return None


def _check_invoice_number(extracted: ExtractedInvoice) -> RejectionReason | None:
    if _is_null_or_blank(extracted.invoice_number):
        return RejectionReason.for_code(RejectionReasonCode.MISSING_INVOICE_NUMBER)
    return None


def _check_invoice_date_present(extracted: ExtractedInvoice) -> RejectionReason | None:
    if extracted.invoice_date_as_written is None and extracted.invoice_date_iso_candidate is None:
        return RejectionReason.for_code(RejectionReasonCode.MISSING_INVOICE_DATE)
    return None


def _check_invoice_date_valid(extracted: ExtractedInvoice) -> RejectionReason | None:
    # Fires whenever some date was extracted but no real date can be derived from it,
    # including an impossible ISO candidate with no as-written value.
    if extracted.invoice_date_as_written is None and extracted.invoice_date_iso_candidate is None:
        return None
    if _parse_iso_date(extracted.invoice_date_iso_candidate) is not None:
        return None
    return RejectionReason.for_code(
        RejectionReasonCode.INVALID_INVOICE_DATE,
        {
            "invoice_date_as_written": extracted.invoice_date_as_written,
            "invoice_date_iso_candidate": extracted.invoice_date_iso_candidate,
        },
    )


def _check_currency_present(extracted: ExtractedInvoice) -> RejectionReason | None:
    if extracted.currency is None:
        return RejectionReason.for_code(RejectionReasonCode.MISSING_CURRENCY)
    return None


def _check_currency_code(extracted: ExtractedInvoice) -> RejectionReason | None:
    if extracted.currency is None:
        return None
    # fullmatch, not match: `^...$` with re.match would also accept a trailing newline.
    if ISO_4217_CODE_PATTERN.fullmatch(extracted.currency) is None:
        return RejectionReason.for_code(RejectionReasonCode.INVALID_CURRENCY_CODE)
    return None


def _check_total_present(extracted: ExtractedInvoice) -> RejectionReason | None:
    if extracted.total is None:
        return RejectionReason.for_code(RejectionReasonCode.MISSING_TOTAL)
    return None


def _check_line_item_amounts(extracted: ExtractedInvoice) -> RejectionReason | None:
    if any(line_item.amount is None for line_item in extracted.line_items):
        return RejectionReason.for_code(RejectionReasonCode.MISSING_LINE_ITEM_AMOUNT)
    return None


def _check_totals_add_up(extracted: ExtractedInvoice) -> RejectionReason | None:
    # Skipped when MISSING_TOTAL or MISSING_LINE_ITEM_AMOUNT applies: the sum can't be computed.
    if extracted.total is None:
        return None
    line_item_amounts = [line_item.amount for line_item in extracted.line_items]
    if any(amount is None for amount in line_item_amounts):
        return None

    line_items_sum = sum((amount for amount in line_item_amounts if amount is not None), Decimal(0))
    tax_amount = extracted.tax_amount if extracted.tax_amount is not None else Decimal(0)
    computed_total = line_items_sum + tax_amount
    if abs(computed_total - extracted.total) <= TOTALS_TOLERANCE:
        return None
    return RejectionReason.for_code(
        RejectionReasonCode.TOTALS_MISMATCH,
        {
            "line_items_sum": str(line_items_sum),
            "tax_amount": None if extracted.tax_amount is None else str(extracted.tax_amount),
            "computed_total": str(computed_total),
            "stated_total": str(extracted.total),
        },
    )


RULE_CHECKS: tuple[Callable[[ExtractedInvoice], RejectionReason | None], ...] = (
    _check_supplier_name,
    _check_invoice_number,
    _check_invoice_date_present,
    _check_invoice_date_valid,
    _check_currency_present,
    _check_currency_code,
    _check_total_present,
    _check_line_item_amounts,
    _check_totals_add_up,
)


def validate_invoice(extracted: ExtractedInvoice) -> ValidatedInvoice:
    """Run every rule, collect every failure, and derive `invoice_date`.

    `accepted` means zero reasons. The extracted values are passed through untouched.
    """
    rejection_reasons = [
        reason for check in RULE_CHECKS if (reason := check(extracted)) is not None
    ]
    status = InvoiceStatus.REJECTED if rejection_reasons else InvoiceStatus.ACCEPTED
    return ValidatedInvoice(
        extracted=extracted,
        status=status,
        rejection_reasons=rejection_reasons,
        invoice_date=_parse_iso_date(extracted.invoice_date_iso_candidate),
    )
