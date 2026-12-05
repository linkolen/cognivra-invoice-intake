import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from invoice_intake_service.domain.invoice import (
    ExtractedInvoice,
    ExtractionRecord,
    InvoiceStatus,
    LineItem,
    NewInvoice,
)
from invoice_intake_service.persistence import invoice_repository
from invoice_intake_service.persistence.database_tables import InvoiceLineItemTable, InvoiceTable
from invoice_intake_service.persistence.invoice_repository import (
    find_invoice_by_id,
    save_invoice_if_new,
)
from invoice_intake_service.validation.invoice_validator import validate_invoice


def build_new_invoice(
    line_items: list[LineItem] | None = None, **extracted_overrides: Any
) -> NewInvoice:
    extracted_fields: dict[str, Any] = {
        "supplier_name": "Acme Supplies Ltd",
        "invoice_number": "A-100",
        "invoice_date_as_written": "05/03/2026",
        "invoice_date_iso_candidate": "2026-03-05",
        "currency": "EUR",
        "total": Decimal("165.00"),
        "tax_amount": Decimal("15.00"),
        "line_items": line_items
        if line_items is not None
        else [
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
    extracted_fields.update(extracted_overrides)
    extracted = ExtractedInvoice(**extracted_fields)
    return NewInvoice(
        source_filename="acme.txt",
        raw_text="raw invoice text",
        validated=validate_invoice(extracted),
        extraction=ExtractionRecord(
            llm_model="fake-model",
            prompt_version="test-1",
            input_tokens=1500,
            output_tokens=500,
            cost_usd=Decimal("0.008000"),
            llm_raw_output=extracted.model_dump(mode="json"),
        ),
    )


def count_rows(session: Session, table: type[InvoiceTable] | type[InvoiceLineItemTable]) -> int:
    return session.scalar(select(func.count()).select_from(table)) or 0


# Round trip


def test_round_trip_keeps_values_exactly_as_extracted(database_session: Session) -> None:
    new_invoice = build_new_invoice(
        supplier_name="  Acme   Supplies Ltd ",
        invoice_date_as_written="31/02/2026",
        invoice_date_iso_candidate="2026-02-31",
        total=Decimal("1842.30"),
        tax_amount=Decimal("240.300"),
        line_items=[
            LineItem(
                description=" Paper, A4 ",
                quantity=Decimal("18450"),
                unit_price=Decimal("0.080"),
                amount=Decimal("1476.00"),
            ),
            LineItem(
                description="Discount",
                quantity=Decimal("1"),
                unit_price=Decimal("-50.00"),
                amount=Decimal("-50.00"),
            ),
            LineItem(description=None, quantity=None, unit_price=None, amount=Decimal("176.00")),
        ],
    )

    saved = save_invoice_if_new(database_session, new_invoice)
    database_session.expire_all()
    reloaded = find_invoice_by_id(database_session, saved.invoice.id)

    assert saved.is_new
    assert reloaded is not None
    assert reloaded.validated.extracted == new_invoice.validated.extracted
    assert reloaded.validated == new_invoice.validated
    assert reloaded.extraction == new_invoice.extraction
    assert reloaded.source_filename == "acme.txt"
    assert reloaded.raw_text == "raw invoice text"
    # Scale is preserved, not just numeric equality.
    assert str(reloaded.validated.extracted.total) == "1842.30"
    assert str(reloaded.validated.extracted.tax_amount) == "240.300"
    assert [str(line.unit_price) for line in reloaded.line_items] == ["0.080", "-50.00", "None"]
    assert reloaded.validated.extracted.supplier_name == "  Acme   Supplies Ltd "
    assert reloaded.validated.invoice_date is None
    assert reloaded.validated.status is InvoiceStatus.REJECTED
    assert str(reloaded.extraction.cost_usd) == "0.008000"


def test_rejection_reasons_round_trip_with_detail(database_session: Session) -> None:
    new_invoice = build_new_invoice(total=Decimal("999.00"))

    saved = save_invoice_if_new(database_session, new_invoice)
    database_session.expire_all()
    reloaded = find_invoice_by_id(database_session, saved.invoice.id)

    assert reloaded is not None
    assert reloaded.validated.rejection_reasons == new_invoice.validated.rejection_reasons
    assert reloaded.validated.rejection_reasons[0].detail["stated_total"] == "999.00"


def test_accepted_invoice_stores_empty_reason_list(database_session: Session) -> None:
    saved = save_invoice_if_new(database_session, build_new_invoice())

    stored_reasons = database_session.scalar(
        select(InvoiceTable.rejection_reasons).where(InvoiceTable.id == saved.invoice.id)
    )
    assert saved.invoice.validated.status is InvoiceStatus.ACCEPTED
    assert stored_reasons == []


def test_find_unknown_id_returns_none(database_session: Session) -> None:
    assert find_invoice_by_id(database_session, uuid.uuid4()) is None


# Duplicate prevention


def test_duplicate_returns_existing_invoice_and_stores_nothing(database_session: Session) -> None:
    first = save_invoice_if_new(database_session, build_new_invoice())
    resend = build_new_invoice(supplier_name="  ACME   supplies  ltd", total=Decimal("1.00"))

    second = save_invoice_if_new(database_session, resend)

    assert first.is_new
    assert not second.is_new
    assert second.invoice.id == first.invoice.id
    assert second.invoice.validated.extracted.total == Decimal("165.00")  # existing, untouched
    assert count_rows(database_session, InvoiceTable) == 1
    assert count_rows(database_session, InvoiceLineItemTable) == 2  # no lines for the duplicate


@pytest.mark.parametrize("first_total", [Decimal("165.00"), Decimal("999.00")])
def test_existing_accepted_or_rejected_invoice_blocks_a_resend(
    database_session: Session, first_total: Decimal
) -> None:
    first = save_invoice_if_new(database_session, build_new_invoice(total=first_total))

    second = save_invoice_if_new(database_session, build_new_invoice())

    assert not second.is_new
    assert second.invoice.id == first.invoice.id
    assert second.invoice.validated.status is first.invoice.validated.status


def test_duplicate_keeps_the_existing_cost(database_session: Session) -> None:
    first = save_invoice_if_new(database_session, build_new_invoice())
    resend = build_new_invoice()
    resend = resend.model_copy(
        update={"extraction": resend.extraction.model_copy(update={"cost_usd": Decimal("1")})}
    )

    second = save_invoice_if_new(database_session, resend)

    assert second.invoice.extraction.cost_usd == first.invoice.extraction.cost_usd


def test_invoices_without_a_number_are_never_deduplicated(database_session: Session) -> None:
    first = save_invoice_if_new(database_session, build_new_invoice(invoice_number=None))
    second = save_invoice_if_new(database_session, build_new_invoice(invoice_number=None))

    assert first.is_new and second.is_new
    assert first.invoice.id != second.invoice.id
    assert count_rows(database_session, InvoiceTable) == 2


def test_invoices_without_a_supplier_are_never_deduplicated(database_session: Session) -> None:
    first = save_invoice_if_new(database_session, build_new_invoice(supplier_name=None))
    second = save_invoice_if_new(database_session, build_new_invoice(supplier_name="   "))

    assert first.is_new and second.is_new
    assert count_rows(database_session, InvoiceTable) == 2


def test_same_number_from_another_supplier_is_a_new_invoice(database_session: Session) -> None:
    save_invoice_if_new(database_session, build_new_invoice())

    other = save_invoice_if_new(database_session, build_new_invoice(supplier_name="Other Co"))

    assert other.is_new


# Line items


def test_line_items_keep_their_printed_order(database_session: Session) -> None:
    descriptions = ["Zeta", "Alpha", "Mu", "Beta", "Omega"]
    line_items = [LineItem(description=text, amount=Decimal(1)) for text in descriptions]

    saved = save_invoice_if_new(database_session, build_new_invoice(line_items=line_items))
    database_session.expire_all()
    reloaded = find_invoice_by_id(database_session, saved.invoice.id)
    stored_positions = database_session.execute(
        select(InvoiceLineItemTable.position, InvoiceLineItemTable.description)
        .where(InvoiceLineItemTable.invoice_id == saved.invoice.id)
        .order_by(InvoiceLineItemTable.position)
    ).all()

    assert reloaded is not None
    assert [line.description for line in reloaded.line_items] == descriptions
    assert [tuple(row) for row in stored_positions] == list(enumerate(descriptions, start=1))


def test_invoice_with_zero_lines_is_stored(database_session: Session) -> None:
    saved = save_invoice_if_new(database_session, build_new_invoice(line_items=[]))

    assert saved.is_new
    assert saved.invoice.line_items == []
    assert count_rows(database_session, InvoiceLineItemTable) == 0


def test_deleting_an_invoice_cascades_to_its_lines(database_session: Session) -> None:
    saved = save_invoice_if_new(database_session, build_new_invoice())
    database_session.expunge_all()

    database_session.execute(delete(InvoiceTable).where(InvoiceTable.id == saved.invoice.id))

    assert count_rows(database_session, InvoiceLineItemTable) == 0


def test_failed_line_insert_rolls_back_the_invoice(
    database_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def line_rows_with_duplicate_position(
        invoice_id: uuid.UUID, new_invoice: NewInvoice
    ) -> list[InvoiceLineItemTable]:
        return [
            InvoiceLineItemTable(id=uuid.uuid4(), invoice_id=invoice_id, position=1),
            InvoiceLineItemTable(id=uuid.uuid4(), invoice_id=invoice_id, position=1),
        ]

    monkeypatch.setattr(invoice_repository, "_line_item_rows", line_rows_with_duplicate_position)

    with pytest.raises(IntegrityError):
        save_invoice_if_new(database_session, build_new_invoice())

    assert count_rows(database_session, InvoiceTable) == 0
    assert count_rows(database_session, InvoiceLineItemTable) == 0
