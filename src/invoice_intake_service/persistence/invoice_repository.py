"""Stores and loads invoices. The only module that maps between ORM rows and domain objects.

Values are written exactly as extracted: no trimming, rounding, re-ordering or recomputing.
Only `supplier_name_normalized` is derived here, for duplicate detection.
"""

import uuid
from typing import Any, NamedTuple

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.orm import Session

from invoice_intake_service.domain.invoice import (
    ExtractedInvoice,
    ExtractionRecord,
    Invoice,
    LineItem,
    NewInvoice,
    ValidatedInvoice,
)
from invoice_intake_service.domain.rejection_reasons import RejectionReason
from invoice_intake_service.persistence.database_tables import (
    ExtractionAttemptTable,
    InvoiceLineItemTable,
    InvoiceTable,
)


class InvoiceSaveResult(NamedTuple):
    invoice: Invoice
    is_new: bool


def save_invoice_if_new(
    session: Session, new_invoice: NewInvoice, request_id: uuid.UUID | None = None
) -> InvoiceSaveResult:
    """Insert the invoice and its lines atomically, or return the existing duplicate.

    Uniqueness is enforced by the partial unique index on
    (`supplier_name_normalized`, `invoice_number`), so concurrent requests cannot both win.
    The caller owns the outer transaction and commits it.
    When the invoice is new, the request's `extraction_attempts` rows are linked to it in the
    same savepoint; a duplicate leaves them unlinked.
    """
    with session.begin_nested():  # savepoint: invoice and lines are stored together or not at all
        inserted_invoice_id = session.execute(
            postgresql_insert(InvoiceTable)
            .values(**_invoice_columns(new_invoice, invoice_id=uuid.uuid4()))
            .on_conflict_do_nothing()
            .returning(InvoiceTable.id)
        ).scalar_one_or_none()
        if inserted_invoice_id is not None:
            session.add_all(_line_item_rows(inserted_invoice_id, new_invoice))
            session.flush()
            if request_id is not None:
                session.execute(
                    update(ExtractionAttemptTable)
                    .where(ExtractionAttemptTable.request_id == request_id)
                    .values(invoice_id=inserted_invoice_id)
                )

    if inserted_invoice_id is None:
        return InvoiceSaveResult(_load_duplicate_of(session, new_invoice), is_new=False)
    return InvoiceSaveResult(_load_invoice(session, inserted_invoice_id), is_new=True)


def find_invoice_by_id(session: Session, invoice_id: uuid.UUID) -> Invoice | None:
    invoice_row = session.get(InvoiceTable, invoice_id)
    return None if invoice_row is None else _to_domain_invoice(invoice_row)


def _normalize_supplier_name(supplier_name: str | None) -> str | None:
    """Trim, lowercase, collapse whitespace. A blank name normalizes to None (no supplier)."""
    if supplier_name is None:
        return None
    normalized = " ".join(supplier_name.split()).lower()
    return normalized or None


def _invoice_columns(new_invoice: NewInvoice, invoice_id: uuid.UUID) -> dict[str, Any]:
    validated = new_invoice.validated
    extracted = validated.extracted
    extraction = new_invoice.extraction
    return {
        "id": invoice_id,
        "source_filename": new_invoice.source_filename,
        "raw_text": new_invoice.raw_text,
        "status": validated.status,
        "rejection_reasons": [
            reason.model_dump(mode="json") for reason in validated.rejection_reasons
        ],
        "supplier_name": extracted.supplier_name,
        "supplier_name_normalized": _normalize_supplier_name(extracted.supplier_name),
        "invoice_number": extracted.invoice_number,
        "invoice_date": validated.invoice_date,
        "invoice_date_as_written": extracted.invoice_date_as_written,
        "invoice_date_iso_candidate": extracted.invoice_date_iso_candidate,
        "currency": extracted.currency,
        "total": extracted.total,
        "tax_amount": extracted.tax_amount,
        "llm_raw_output": extraction.llm_raw_output,
        "llm_model": extraction.llm_model,
        "prompt_version": extraction.prompt_version,
        "input_tokens": extraction.input_tokens,
        "output_tokens": extraction.output_tokens,
        "cost_usd": extraction.cost_usd,
    }


def _line_item_rows(invoice_id: uuid.UUID, new_invoice: NewInvoice) -> list[InvoiceLineItemTable]:
    return [
        InvoiceLineItemTable(
            id=uuid.uuid4(),
            invoice_id=invoice_id,
            position=index + 1,  # position == index in the LLM array + 1
            description=line_item.description,
            quantity=line_item.quantity,
            unit_price=line_item.unit_price,
            amount=line_item.amount,
        )
        for index, line_item in enumerate(new_invoice.validated.extracted.line_items)
    ]


def _load_invoice(session: Session, invoice_id: uuid.UUID) -> Invoice:
    invoice_row = session.execute(
        select(InvoiceTable)
        .where(InvoiceTable.id == invoice_id)
        .execution_options(populate_existing=True)
    ).scalar_one()
    return _to_domain_invoice(invoice_row)


def _load_duplicate_of(session: Session, new_invoice: NewInvoice) -> Invoice:
    extracted = new_invoice.validated.extracted
    existing_row = session.execute(
        select(InvoiceTable).where(
            InvoiceTable.supplier_name_normalized
            == _normalize_supplier_name(extracted.supplier_name),
            InvoiceTable.invoice_number == extracted.invoice_number,
        )
    ).scalar_one_or_none()
    if existing_row is None:
        raise RuntimeError("Insert conflicted but no existing invoice matches the duplicate key.")
    return _to_domain_invoice(existing_row)


def _to_domain_invoice(invoice_row: InvoiceTable) -> Invoice:
    # Columns this service always writes are nullable in the schema; a null here means bad data,
    # so domain validation is left to fail loudly instead of filling in defaults.
    extracted = ExtractedInvoice(
        supplier_name=invoice_row.supplier_name,
        invoice_number=invoice_row.invoice_number,
        invoice_date_as_written=invoice_row.invoice_date_as_written,
        invoice_date_iso_candidate=invoice_row.invoice_date_iso_candidate,
        currency=invoice_row.currency,
        total=invoice_row.total,
        tax_amount=invoice_row.tax_amount,
        line_items=[
            LineItem(
                description=line_row.description,
                quantity=line_row.quantity,
                unit_price=line_row.unit_price,
                amount=line_row.amount,
            )
            for line_row in invoice_row.line_items  # ordered by position
        ],
    )
    return Invoice(
        id=invoice_row.id,
        created_at=invoice_row.created_at,
        source_filename=invoice_row.source_filename,
        raw_text=invoice_row.raw_text,
        validated=ValidatedInvoice(
            extracted=extracted,
            status=invoice_row.status,
            rejection_reasons=[
                RejectionReason.model_validate(reason) for reason in invoice_row.rejection_reasons
            ],
            invoice_date=invoice_row.invoice_date,
        ),
        extraction=ExtractionRecord(
            llm_model=invoice_row.llm_model,
            prompt_version=invoice_row.prompt_version,
            input_tokens=invoice_row.input_tokens,
            output_tokens=invoice_row.output_tokens,
            cost_usd=invoice_row.cost_usd,
            llm_raw_output=invoice_row.llm_raw_output,
        ),
    )
