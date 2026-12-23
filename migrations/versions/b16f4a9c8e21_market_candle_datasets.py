"""B16: immutable provenance of historical candle datasets.

Revision ID: b16f4a9c8e21
Revises: b5a1c3e5f7d9
Create Date: 2026-12-22
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b16f4a9c8e21"
down_revision: Union[str, None] = "b5a1c3e5f7d9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None
TABLE = "market_candle_datasets_v1"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        raise RuntimeError(f"{TABLE} already exists before its Alembic revision b16f4a9c8e21")
    op.create_table(
        TABLE,
        sa.Column("symbol", sa.String(64), nullable=False),
        sa.Column("timeframe", sa.String(16), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("asset_class", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(128), nullable=False),
        sa.Column("provider_symbol", sa.String(64), nullable=False),
        sa.Column("dataset_sha256", sa.String(64), nullable=False),
        sa.Column("manifest_path", sa.String(256), nullable=False),
        sa.Column("source_url", sa.String(512), nullable=False),
        sa.Column("price_unit", sa.String(24), nullable=False),
        sa.Column("quote_status", sa.String(96), nullable=False),
        sa.Column("volume_unit", sa.String(128), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("first_timestamp", sa.DateTime(), nullable=False),
        sa.Column("last_timestamp", sa.DateTime(), nullable=False),
        sa.Column("certification", sa.String(256), nullable=False),
        sa.Column("ingested_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("symbol", "timeframe", "source", "asset_class", name="pk_market_candle_datasets_v1"),
    )


def downgrade() -> None:
    # Only this revision's own evidence gates this revision. Empty additive
    # databases can downgrade; unrelated vault/ledger/candle fixtures must
    # continue to reach their own explicit fail-closed downgrade guards.
    bind = op.get_bind()
    if not sa.inspect(bind).has_table(TABLE):
        return
    if bind.execute(sa.text(f"SELECT COUNT(*) FROM {TABLE}")).scalar_one() == 0:
        op.drop_table(TABLE)
        return
    evidence = ["B16 dataset provenance is retained; delete provenance explicitly first"]
    if sa.inspect(bind).has_table("equity_ledger_v1") and bind.execute(sa.text("SELECT COUNT(*) FROM equity_ledger_v1")).scalar_one():
        evidence.insert(0, "equity_ledger_v1 contains audit evidence")
    if sa.inspect(bind).has_table("market_candles") and bind.execute(sa.text("SELECT COUNT(*) FROM market_candles")).scalar_one():
        evidence.insert(0, "candles from multiple providers or retained historical rows")
    raise RuntimeError("Downgrade blocked: " + "; ".join(evidence))
