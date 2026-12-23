"""B4-LIVE — durable per-user live execution arm.

Revision ID: b4d2e4f6a8c0
Revises: b4f7c2e9a1d8
Create Date: 2026-12-08

Aditivo: cria apenas `live_execution_arm_v1`. A ausência de linha é o estado
seguro (desarmado); reinício do processo não rearma nada.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b4d2e4f6a8c0"
down_revision: Union[str, None] = "b4f7c2e9a1d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("live_execution_arm_v1"):
        raise RuntimeError(
            "Upgrade blocked: live_execution_arm_v1 já existe antes da revisão b4d2e4f6a8c0"
        )
    op.create_table(
        "live_execution_arm_v1",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("credential_id", sa.String(length=36), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False, server_default="live"),
        sa.Column("armed_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("armed_by", sa.String(length=36), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint(
            "environment = 'live'", name="ck_live_execution_arm_v1_environment"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user_v1.id"],
            name="fk_live_execution_arm_v1_user",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            ["exchange_credential_v1.credential_id"],
            name="fk_live_execution_arm_v1_credential",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_index(
        "ix_live_execution_arm_v1_expires_at",
        "live_execution_arm_v1",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_live_execution_arm_v1_expires_at", table_name="live_execution_arm_v1")
    op.drop_table("live_execution_arm_v1")
