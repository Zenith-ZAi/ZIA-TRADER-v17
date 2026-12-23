"""B5 — position ledger with fees, partial exits and realized P&L.

Revision ID: b5a1c3e5f7d9
Revises: b4d2e4f6a8c0
Create Date: 2026-12-08

Aditivo: cria `position_ledger_v1` e `position_fill_v1`. Nenhuma tabela B3/B4 é
alterada. A ausência de linha aberta continua sendo o estado seguro.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b5a1c3e5f7d9"
down_revision: Union[str, None] = "b4d2e4f6a8c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in ("position_ledger_v1", "position_fill_v1"):
        if inspector.has_table(table):
            raise RuntimeError(f"Upgrade blocked: {table} já existe antes da revisão b5a1c3e5f7d9")

    op.create_table(
        "position_ledger_v1",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("average_entry_price", sa.Float(), nullable=False),
        sa.Column("fees_paid", sa.Float(), nullable=False),
        sa.Column("entry_fees_paid", sa.Float(), nullable=False),
        sa.Column("realized_pnl", sa.Float(), nullable=False),
        sa.Column("stop_loss", sa.Float(), nullable=True),
        sa.Column("take_profit", sa.Float(), nullable=True),
        sa.Column("breakeven_trigger", sa.Float(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_order_id", sa.String(length=128), nullable=True),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("quantity >= 0", name="ck_position_ledger_v1_quantity"),
        sa.CheckConstraint("fees_paid >= 0", name="ck_position_ledger_v1_fees"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_position_ledger_v1_account_symbol_status",
        "position_ledger_v1",
        ["account_id", "symbol", "status"],
    )
    op.create_index(
        "ix_position_ledger_v1_status_updated",
        "position_ledger_v1",
        ["status", "updated_at"],
    )

    op.create_table(
        "position_fill_v1",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("fill_key", sa.String(length=160), nullable=False),
        sa.Column("position_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=8), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("fee", sa.Float(), nullable=False),
        sa.Column("realized_pnl", sa.Float(), nullable=False),
        sa.Column("order_id", sa.String(length=128), nullable=True),
        sa.Column("client_order_id", sa.String(length=128), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("filled_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["position_ledger_v1.id"],
            name="fk_position_fill_v1_position",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fill_key", name="uq_position_fill_v1_fill_key"),
    )
    op.create_index(
        "ix_position_fill_v1_account_symbol_time",
        "position_fill_v1",
        ["account_id", "symbol", "filled_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_position_fill_v1_account_symbol_time", table_name="position_fill_v1")
    op.drop_table("position_fill_v1")
    op.drop_index("ix_position_ledger_v1_status_updated", table_name="position_ledger_v1")
    op.drop_index("ix_position_ledger_v1_account_symbol_status", table_name="position_ledger_v1")
    op.drop_table("position_ledger_v1")
