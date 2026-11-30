"""add durable envelope-encryption store for exchange credentials

Revision ID: d4b8f1c7a2e5
Revises: c3f1e2a9b7d4
Create Date: 2026-11-29

Guarda apenas ciphertext devolvido pelo AWS KMS. A tabela não tem coluna de
plaintext por construção; o vínculo com a credencial vive no `EncryptionContext`
usado no encrypt/decrypt, não no schema.

Downgrade é bloqueado quando existirem linhas: apagar ciphertext provisionado
destrói credenciais em uso e não pode acontecer por acidente de rollback.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d4b8f1c7a2e5"
down_revision: Union[str, None] = "c3f1e2a9b7d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "credential_ciphertext_v1"


def _table_exists(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _table_exists(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("credential", sa.String(length=128), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("kms_key_id", sa.String(length=256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "credential", name="uq_credential_ciphertext_v1_identity"
        ),
        sa.CheckConstraint(
            "version >= 1", name="ck_credential_ciphertext_v1_version_positive"
        ),
        sa.CheckConstraint(
            "length(trim(provider)) > 0 AND length(trim(credential)) > 0",
            name="ck_credential_ciphertext_v1_identity_nonempty",
        ),
        sa.CheckConstraint(
            "length(ciphertext) > 0",
            name="ck_credential_ciphertext_v1_ciphertext_nonempty",
        ),
    )


def downgrade() -> None:
    if not _table_exists(TABLE):
        return
    rows = op.get_bind().execute(sa.text(f"SELECT COUNT(*) FROM {TABLE}")).scalar_one()
    if rows:
        raise RuntimeError(
            f"Downgrade blocked: {TABLE} contains {rows} provisioned credential(s); "
            "delete or export them explicitly before downgrading"
        )
    op.drop_table(TABLE)
