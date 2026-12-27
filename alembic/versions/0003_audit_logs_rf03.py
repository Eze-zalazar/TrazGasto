"""Add immutable audit_logs table for RF-03

Revision ID: 0003_audit_logs_rf03
Revises: 0002_invoices_rf02
Create Date: 2026-12-26 22:55:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_audit_logs_rf03"
down_revision: Union[str, Sequence[str], None] = "0002_invoices_rf02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("invoice_id", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("trace_id", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_audit_logs_invoice_id", "audit_logs", ["invoice_id"], unique=False
    )

    if op.get_bind().dialect.name == "mssql":
        op.execute(
            """
            CREATE TRIGGER tr_audit_logs_immutable
            ON audit_logs
            INSTEAD OF UPDATE, DELETE
            AS
            BEGIN
                SET NOCOUNT ON;
                RAISERROR('audit_logs is immutable: UPDATE and DELETE are not allowed', 16, 1);
                ROLLBACK TRANSACTION;
            END
            """
        )


def downgrade() -> None:
    if op.get_bind().dialect.name == "mssql":
        op.execute("DROP TRIGGER IF EXISTS tr_audit_logs_immutable")
    op.drop_index("ix_audit_logs_invoice_id", table_name="audit_logs")
    op.drop_table("audit_logs")
