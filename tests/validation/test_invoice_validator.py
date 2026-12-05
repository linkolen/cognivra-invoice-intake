from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from invoice_intake_service.domain.invoice import ExtractedInvoice, InvoiceStatus, LineItem
from invoice_intake_service.domain.rejection_reasons import RejectionReasonCode
from invoice_intake_service.validation.invoice_validator import validate_invoice

Code = RejectionReasonCode


def build_invoice(**overrides: Any) -> ExtractedInvoice:
    """A generic valid invoice: 100.00 + 50.00 + 15.00 tax = 165.00."""
    fields: dict[str, Any] = {
        "supplier_name": "Acme Supplies Ltd",
        "invoice_number": "A-100",
        "invoice_date_as_written": "05/03/2026",
        "invoice_date_iso_candidate": "2026-03-05",
        "currency": "EUR",
        "total": Decimal("165.00"),
        "tax_amount": Decimal("15.00"),
        "line_items": [
            LineItem(
                description="Widget",
                quantity=Decimal(2),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            ),
            LineItem(
                description="Gadget",
                quantity=Decimal(1),
                unit_price=Decimal("50.00"),
                amount=Decimal("50.00"),
            ),
        ],
    }
    fields.update(overrides)
    return ExtractedInvoice(**fields)


def reason_codes(extracted: ExtractedInvoice) -> list[RejectionReasonCode]:
    return [reason.code for reason in validate_invoice(extracted).rejection_reasons]


# Happy path


def test_valid_invoice_is_accepted_with_no_reasons() -> None:
    validated = validate_invoice(build_invoice())

    assert validated.status is InvoiceStatus.ACCEPTED
    assert validated.rejection_reasons == []
    assert validated.invoice_date == date(2026, 3, 5)


def test_discount_line_with_negative_amount_is_accepted() -> None:
    extracted = build_invoice(
        total=Decimal("145.00"),
        line_items=[
            LineItem(description="Widget", amount=Decimal("150.00")),
            LineItem(
                description="Discount", unit_price=Decimal("-20.00"), amount=Decimal("-20.00")
            ),
        ],
    )

    assert validate_invoice(extracted).status is InvoiceStatus.ACCEPTED


# One test per rejection code


@pytest.mark.parametrize("supplier_name", [None, "", "   "])
def test_missing_supplier_name(supplier_name: str | None) -> None:
    assert reason_codes(build_invoice(supplier_name=supplier_name)) == [Code.MISSING_SUPPLIER_NAME]


@pytest.mark.parametrize("invoice_number", [None, "", "  \t"])
def test_missing_invoice_number(invoice_number: str | None) -> None:
    assert reason_codes(build_invoice(invoice_number=invoice_number)) == [
        Code.MISSING_INVOICE_NUMBER
    ]


def test_missing_invoice_date_when_both_date_fields_are_null() -> None:
    extracted = build_invoice(invoice_date_as_written=None, invoice_date_iso_candidate=None)

    validated = validate_invoice(extracted)

    assert [reason.code for reason in validated.rejection_reasons] == [Code.MISSING_INVOICE_DATE]
    assert validated.invoice_date is None


@pytest.mark.parametrize("iso_candidate", ["2026-02-31", "2026-13-01", None])
def test_invalid_invoice_date(iso_candidate: str | None) -> None:
    extracted = build_invoice(
        invoice_date_as_written="31/02/2026", invoice_date_iso_candidate=iso_candidate
    )

    validated = validate_invoice(extracted)

    assert [reason.code for reason in validated.rejection_reasons] == [Code.INVALID_INVOICE_DATE]
    assert validated.invoice_date is None
    assert validated.extracted.invoice_date_as_written == "31/02/2026"
    assert validated.extracted.invoice_date_iso_candidate == iso_candidate


@pytest.mark.parametrize("iso_candidate", ["2026-02-31", "not a date"])
def test_invalid_iso_candidate_without_written_date_is_rejected(iso_candidate: str) -> None:
    extracted = build_invoice(
        invoice_date_as_written=None, invoice_date_iso_candidate=iso_candidate
    )

    validated = validate_invoice(extracted)

    assert validated.status is InvoiceStatus.REJECTED
    assert [reason.code for reason in validated.rejection_reasons] == [Code.INVALID_INVOICE_DATE]
    assert validated.rejection_reasons[0].detail == {
        "invoice_date_as_written": None,
        "invoice_date_iso_candidate": iso_candidate,
    }
    assert validated.invoice_date is None


def test_valid_iso_candidate_without_written_date_is_accepted() -> None:
    extracted = build_invoice(invoice_date_as_written=None, invoice_date_iso_candidate="2026-03-05")

    validated = validate_invoice(extracted)

    assert validated.status is InvoiceStatus.ACCEPTED
    assert validated.invoice_date == date(2026, 3, 5)


def test_missing_currency() -> None:
    assert reason_codes(build_invoice(currency=None)) == [Code.MISSING_CURRENCY]


@pytest.mark.parametrize("currency", ["eur", "EU", "EURO", "€", "", "EUR\n", " EUR"])
def test_invalid_currency_code(currency: str) -> None:
    assert reason_codes(build_invoice(currency=currency)) == [Code.INVALID_CURRENCY_CODE]


def test_missing_total_skips_totals_check() -> None:
    assert reason_codes(build_invoice(total=None)) == [Code.MISSING_TOTAL]


def test_missing_line_item_amount_skips_totals_check() -> None:
    extracted = build_invoice(
        line_items=[
            LineItem(description="Widget", amount=Decimal("150.00")),
            LineItem(description="No amount", amount=None),
        ],
    )

    assert reason_codes(extracted) == [Code.MISSING_LINE_ITEM_AMOUNT]


def test_totals_mismatch() -> None:
    assert reason_codes(build_invoice(total=Decimal("175.00"))) == [Code.TOTALS_MISMATCH]


# Totals rule details


def test_totals_within_one_cent_are_accepted() -> None:
    assert reason_codes(build_invoice(total=Decimal("165.01"))) == []
    assert reason_codes(build_invoice(total=Decimal("164.99"))) == []


def test_totals_just_over_one_cent_are_rejected() -> None:
    assert reason_codes(build_invoice(total=Decimal("165.011"))) == [Code.TOTALS_MISMATCH]


def test_missing_tax_counts_as_zero() -> None:
    assert reason_codes(build_invoice(tax_amount=None, total=Decimal("150.00"))) == []


def test_zero_lines_are_rejected_unless_tax_equals_total() -> None:
    assert reason_codes(build_invoice(line_items=[])) == [Code.TOTALS_MISMATCH]
    assert reason_codes(build_invoice(line_items=[], total=Decimal("15.00"))) == []


def test_totals_mismatch_detail_holds_the_evidence() -> None:
    validated = validate_invoice(build_invoice(total=Decimal("175.00")))

    assert validated.rejection_reasons[0].detail == {
        "line_items_sum": "150.00",
        "tax_amount": "15.00",
        "computed_total": "165.00",
        "stated_total": "175.00",
    }


def test_totals_mismatch_detail_shows_missing_tax_as_null() -> None:
    validated = validate_invoice(build_invoice(tax_amount=None))

    assert validated.rejection_reasons[0].detail == {
        "line_items_sum": "150.00",
        "tax_amount": None,
        "computed_total": "150.00",
        "stated_total": "165.00",
    }


def test_invalid_invoice_date_detail_holds_the_evidence() -> None:
    extracted = build_invoice(
        invoice_date_as_written="31/02/2026", invoice_date_iso_candidate="2026-02-31"
    )

    reason = validate_invoice(extracted).rejection_reasons[0]

    assert reason.message == "Invoice date is not a valid date."
    assert reason.detail == {
        "invoice_date_as_written": "31/02/2026",
        "invoice_date_iso_candidate": "2026-02-31",
    }


# Collecting, status, immutability


def test_all_failures_are_collected_not_just_the_first() -> None:
    extracted = build_invoice(
        invoice_number=None,
        invoice_date_as_written="31/02/2026",
        invoice_date_iso_candidate="2026-02-31",
        currency="euro",
        total=Decimal("999.00"),
    )

    assert reason_codes(extracted) == [
        Code.MISSING_INVOICE_NUMBER,
        Code.INVALID_INVOICE_DATE,
        Code.INVALID_CURRENCY_CODE,
        Code.TOTALS_MISMATCH,
    ]


def test_empty_extraction_is_rejected_with_every_missing_field() -> None:
    validated = validate_invoice(ExtractedInvoice())

    assert validated.status is InvoiceStatus.REJECTED
    assert [reason.code for reason in validated.rejection_reasons] == [
        Code.MISSING_SUPPLIER_NAME,
        Code.MISSING_INVOICE_NUMBER,
        Code.MISSING_INVOICE_DATE,
        Code.MISSING_CURRENCY,
        Code.MISSING_TOTAL,
    ]


@pytest.mark.parametrize(
    "extracted",
    [
        build_invoice(),
        build_invoice(total=None),
        ExtractedInvoice(),
        build_invoice(line_items=[]),
        build_invoice(currency="x"),
    ],
)
def test_status_is_never_null_and_matches_reasons(extracted: ExtractedInvoice) -> None:
    validated = validate_invoice(extracted)

    assert validated.status in (InvoiceStatus.ACCEPTED, InvoiceStatus.REJECTED)
    assert (validated.status is InvoiceStatus.ACCEPTED) == (validated.rejection_reasons == [])


def test_input_is_not_mutated() -> None:
    extracted = build_invoice(
        supplier_name="  Acme  Supplies ",
        invoice_date_as_written="31/02/2026",
        invoice_date_iso_candidate="2026-02-31",
        total=Decimal("999.000"),
    )
    snapshot_before = extracted.model_dump()

    validated = validate_invoice(extracted)

    assert extracted.model_dump() == snapshot_before
    assert validated.extracted == extracted
    assert validated.extracted.supplier_name == "  Acme  Supplies "
    assert str(validated.extracted.total) == "999.000"
