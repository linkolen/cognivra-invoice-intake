"""Create extraction_attempts.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

attempt_outcome = postgresql.ENUM(
    "success", "retryable_error", "fatal_error", name="extraction_attempt_outcome"
)


def upgrade() -> None:
    op.create_table(
        "extraction_attempts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("request_id", sa.UUID(), nullable=False),
        sa.Column("invoice_id", sa.UUID(), nullable=True),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("outcome", attempt_outcome, nullable=False),
        sa.Column("error_type", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 6), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"], ["invoices.id"], name="fk_extraction_attempts_invoice_id_invoices"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_extraction_attempts"),
    )
    op.create_index(
        "ix_extraction_attempts_request_id", "extraction_attempts", ["request_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_extraction_attempts_request_id", table_name="extraction_attempts")
    op.drop_table("extraction_attempts")
    attempt_outcome.drop(op.get_bind(), checkfirst=True)
