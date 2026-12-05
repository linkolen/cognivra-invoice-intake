"""SQLAlchemy ORM models. They never leave `persistence/`; the repository maps them."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from invoice_intake_service.domain.extraction_attempt import AttemptOutcome
from invoice_intake_service.domain.invoice import InvoiceStatus

# Deterministic constraint names, so migrations and the models agree.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


invoice_status_enum = Enum(
    InvoiceStatus,
    name="invoice_status",
    values_callable=lambda statuses: [status.value for status in statuses],
)


class InvoiceTable(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        # Duplicate prevention lives in the database so it holds under concurrency.
        Index(
            "uq_invoices_supplier_name_normalized_invoice_number",
            "supplier_name_normalized",
            "invoice_number",
            unique=True,
            postgresql_where=text(
                "invoice_number IS NOT NULL AND supplier_name_normalized IS NOT NULL"
            ),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    source_filename: Mapped[str | None] = mapped_column(Text)
    raw_text: Mapped[str | None] = mapped_column(Text)
    status: Mapped[InvoiceStatus] = mapped_column(invoice_status_enum, nullable=False)
    rejection_reasons: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    supplier_name: Mapped[str | None] = mapped_column(Text)
    supplier_name_normalized: Mapped[str | None] = mapped_column(Text)
    invoice_number: Mapped[str | None] = mapped_column(Text)
    invoice_date: Mapped[date | None] = mapped_column(Date)
    invoice_date_as_written: Mapped[str | None] = mapped_column(Text)
    invoice_date_iso_candidate: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str | None] = mapped_column(Text)
    # Unconstrained numeric: no fixed scale, so values are never rounded on storage.
    total: Mapped[Decimal | None] = mapped_column(Numeric)
    tax_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    llm_raw_output: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    llm_model: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 6))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    line_items: Mapped[list["InvoiceLineItemTable"]] = relationship(
        back_populates="invoice",
        cascade="all, delete-orphan",
        order_by="InvoiceLineItemTable.position",
        lazy="selectin",
    )


class InvoiceLineItemTable(Base):
    __tablename__ = "invoice_line_items"
    __table_args__ = (UniqueConstraint("invoice_id", "position"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("invoices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric)
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric)
    amount: Mapped[Decimal | None] = mapped_column(Numeric)

    invoice: Mapped[InvoiceTable] = relationship(back_populates="line_items")


attempt_outcome_enum = Enum(
    AttemptOutcome,
    name="extraction_attempt_outcome",
    values_callable=lambda outcomes: [outcome.value for outcome in outcomes],
)


class ExtractionAttemptTable(Base):
    """One row per LLM call, written in its own short transaction as the call ends.

    `invoice_id` is set in the transaction that inserts a new invoice; it stays null for failed
    and duplicate requests, whose attempts are still kept (linked by `request_id`).
    """

    __tablename__ = "extraction_attempts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id")
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    outcome: Mapped[AttemptOutcome] = mapped_column(attempt_outcome_enum, nullable=False)
    error_type: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
