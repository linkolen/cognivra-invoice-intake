from decimal import Decimal

import pytest
from pydantic import ValidationError

from invoice_intake_service.domain.invoice import ExtractedInvoice, LineItem
from invoice_intake_service.domain.rejection_reasons import (
    REJECTION_REASON_MESSAGES,
    RejectionReason,
    RejectionReasonCode,
)


def test_every_rejection_code_has_a_message() -> None:
    assert set(REJECTION_REASON_MESSAGES) == set(RejectionReasonCode)


def test_rejection_reason_uses_the_canonical_message() -> None:
    reason = RejectionReason.for_code(
        RejectionReasonCode.TOTALS_MISMATCH, {"stated_total": "4539.00"}
    )

    assert reason.message == "Line items plus tax do not add up to the stated total."
    assert reason.detail == {"stated_total": "4539.00"}


def test_decimal_strings_convert_without_loss() -> None:
    extracted = ExtractedInvoice.model_validate_json(
        '{"total": "1842.30", "line_items": [{"quantity": "18450", "unit_price": "0.080",'
        ' "amount": "-50.00"}]}'
    )

    assert extracted.total == Decimal("1842.30")
    assert str(extracted.total) == "1842.30"
    assert extracted.line_items[0].unit_price == Decimal("0.080")
    assert extracted.line_items[0].amount == Decimal("-50.00")


def test_all_fields_default_to_null() -> None:
    extracted = ExtractedInvoice()

    assert extracted.supplier_name is None
    assert extracted.total is None
    assert extracted.line_items == []


def test_extracted_invoice_is_immutable() -> None:
    extracted = ExtractedInvoice(supplier_name="Acme", line_items=[LineItem(amount=Decimal(1))])

    with pytest.raises(ValidationError):
        extracted.supplier_name = "Other"  # type: ignore[misc]
