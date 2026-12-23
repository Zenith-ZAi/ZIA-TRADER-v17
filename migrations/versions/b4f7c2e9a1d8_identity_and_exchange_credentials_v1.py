"""B4 — multi-user identity, sessions and per-user exchange credentials.

Revision ID: b4f7c2e9a1d8
Revises: d4b8f1c7a2e5
Create Date: 2026-12-04

Escopo deliberadamente aditivo: nenhuma tabela B1/B2/B3 é alterada. As tabelas
de credencial não possuem coluna de plaintext; o segredo vive apenas no blob do
KMS. Em PostgreSQL, RLS com FORCE é habilitado nas duas tabelas de credencial e
usa `current_setting('app.user_id', true)`; a aplicação define esse valor por
transação. Sem o setting, a política não devolve linhas (fail-closed).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b4f7c2e9a1d8"
down_revision: Union[str, None] = "d4b8f1c7a2e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_UUID = (
    "length(id) = 36 AND lower(id) = id "
    "AND substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' "
    "AND substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'"
)
_UUID_CREDENTIAL = _UUID.replace("id", "credential_id")
_ACTIVE_CREDENTIALS = "status IN ('pending_validation', 'active', 'invalid')"

TABLES = (
    "execution_control_v1",
    "live_authorization_v1",
    "exchange_credential_ciphertext_v1",
    "exchange_credential_v1",
    "user_secret_ciphertext_v1",
    "user_mfa_v1",
    "password_reset_v1",
    "auth_audit_event_v1",
    "auth_login_attempt_v1",
    "auth_refresh_token_v1",
    "auth_session_v1",
    "app_user_v1",
)


def _ensure_no_preexisting_tables(bind) -> None:
    inspector = sa.inspect(bind)
    existing = [table for table in TABLES if inspector.has_table(table)]
    if existing:
        raise RuntimeError(
            "Upgrade blocked: B4 tables already exist before their Alembic "
            f"revision: {', '.join(existing)}"
        )


def _enable_rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in ("exchange_credential_v1", "exchange_credential_ciphertext_v1"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner_select ON {table} FOR SELECT "
            "USING (user_id = current_setting('app.user_id', true))"
        )
        op.execute(
            f"CREATE POLICY {table}_owner_insert ON {table} FOR INSERT "
            "WITH CHECK (user_id = current_setting('app.user_id', true))"
        )
        op.execute(
            f"CREATE POLICY {table}_owner_update ON {table} FOR UPDATE "
            "USING (user_id = current_setting('app.user_id', true)) "
            "WITH CHECK (user_id = current_setting('app.user_id', true))"
        )
        op.execute(
            f"CREATE POLICY {table}_owner_delete ON {table} FOR DELETE "
            "USING (user_id = current_setting('app.user_id', true))"
        )


def _disable_rls() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in ("exchange_credential_v1", "exchange_credential_ciphertext_v1"):
        for action in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS {table}_owner_{action} ON {table}")
        op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")


def upgrade() -> None:
    bind = op.get_bind()
    _ensure_no_preexisting_tables(bind)

    op.create_table(
        "app_user_v1",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="trader"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("failed_login_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column("last_login_at", sa.DateTime(), nullable=True),
        sa.Column("password_changed_at", sa.DateTime(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("username"),
        sa.UniqueConstraint("email"),
        sa.CheckConstraint(_UUID, name="ck_app_user_v1_id_canonical_uuid"),
        sa.CheckConstraint(
            "username = lower(username) AND length(username) BETWEEN 3 AND 64",
            name="ck_app_user_v1_username_canonical",
        ),
        sa.CheckConstraint("role IN ('admin', 'trader', 'viewer')", name="ck_app_user_v1_role"),
        sa.CheckConstraint(
            "status IN ('active', 'disabled', 'pending')", name="ck_app_user_v1_status"
        ),
        sa.CheckConstraint("token_version >= 1", name="ck_app_user_v1_token_version_positive"),
        sa.CheckConstraint(
            "failed_login_count >= 0", name="ck_app_user_v1_failed_login_nonnegative"
        ),
    )

    op.create_table(
        "auth_session_v1",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("mfa_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("csrf_token_hash", sa.String(length=64), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("user_agent_hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_reason", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user_v1.id"], name="fk_auth_session_v1_user", ondelete="RESTRICT"
        ),
        sa.CheckConstraint(_UUID, name="ck_auth_session_v1_id_canonical_uuid"),
        sa.CheckConstraint(
            "status IN ('active', 'revoked', 'expired')", name="ck_auth_session_v1_status"
        ),
    )
    op.create_index("ix_auth_session_v1_user_id", "auth_session_v1", ["user_id"])
    op.create_index(
        "ix_auth_session_v1_user_status", "auth_session_v1", ["user_id", "status"]
    )
    op.create_index("ix_auth_session_v1_expires_at", "auth_session_v1", ["expires_at"])

    op.create_table(
        "auth_refresh_token_v1",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("issued_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("replaced_by_hash", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["auth_session_v1.id"],
            name="fk_auth_refresh_token_v1_session",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(_UUID, name="ck_auth_refresh_token_v1_id_canonical_uuid"),
        sa.CheckConstraint(
            "status IN ('active', 'used', 'revoked')", name="ck_auth_refresh_token_v1_status"
        ),
    )
    op.create_index("ix_auth_refresh_token_v1_session_id", "auth_refresh_token_v1", ["session_id"])
    op.create_index(
        "ix_auth_refresh_token_v1_session",
        "auth_refresh_token_v1",
        ["session_id", "status"],
    )

    op.create_table(
        "auth_login_attempt_v1",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("attempted_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "length(trim(username)) > 0", name="ck_auth_login_attempt_v1_username_nonempty"
        ),
    )
    op.create_index(
        "ix_auth_login_attempt_v1_username_time",
        "auth_login_attempt_v1",
        ["username", "attempted_at"],
    )
    op.create_index(
        "ix_auth_login_attempt_v1_ip_time", "auth_login_attempt_v1", ["ip_hash", "attempted_at"]
    )

    op.create_table(
        "auth_audit_event_v1",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=True),
        sa.Column("username", sa.String(length=64), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ip_hash", sa.String(length=64), nullable=True),
        sa.Column("user_agent_hash", sa.String(length=64), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=True),
        sa.Column("detail_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_auth_audit_event_v1_type_time", "auth_audit_event_v1", ["event_type", "created_at"]
    )
    op.create_index(
        "ix_auth_audit_event_v1_user_time", "auth_audit_event_v1", ["user_id", "created_at"]
    )
    op.create_index("ix_auth_audit_event_v1_created_at", "auth_audit_event_v1", ["created_at"])

    op.create_table(
        "password_reset_v1",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("requested_ip_hash", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user_v1.id"], name="fk_password_reset_v1_user", ondelete="RESTRICT"
        ),
        sa.CheckConstraint(_UUID, name="ck_password_reset_v1_id_canonical_uuid"),
    )
    op.create_index("ix_password_reset_v1_user_id", "password_reset_v1", ["user_id"])
    op.create_index("ix_password_reset_v1_user", "password_reset_v1", ["user_id", "used_at"])

    op.create_table(
        "user_mfa_v1",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False, server_default="totp"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("user_id"),
        sa.ForeignKeyConstraint(
            ["user_id"], ["app_user_v1.id"], name="fk_user_mfa_v1_user", ondelete="CASCADE"
        ),
        sa.CheckConstraint("method IN ('totp')", name="ck_user_mfa_v1_method"),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'disabled')", name="ck_user_mfa_v1_status"
        ),
    )

    op.create_table(
        "user_secret_ciphertext_v1",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("secret_type", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("kms_key_id", sa.String(length=256), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "secret_type", name="uq_user_secret_ciphertext_v1_identity"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user_v1.id"],
            name="fk_user_secret_ciphertext_v1_user",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "secret_type IN ('mfa_totp')", name="ck_user_secret_ciphertext_v1_type"
        ),
        sa.CheckConstraint("version >= 1", name="ck_user_secret_ciphertext_v1_version_positive"),
        sa.CheckConstraint(
            "length(ciphertext) > 0", name="ck_user_secret_ciphertext_v1_ciphertext_nonempty"
        ),
    )
    op.create_index(
        "ix_user_secret_ciphertext_v1_user_id", "user_secret_ciphertext_v1", ["user_id"]
    )

    op.create_table(
        "exchange_credential_v1",
        sa.Column("credential_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("account_label", sa.String(length=64), nullable=False),
        sa.Column(
            "status", sa.String(length=24), nullable=False, server_default="pending_validation"
        ),
        sa.Column("encrypted_key_reference", sa.String(length=128), nullable=True),
        sa.Column("encrypted_secret_reference", sa.String(length=128), nullable=True),
        sa.Column("key_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("secret_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("validation_status", sa.String(length=32), nullable=False, server_default="unverified"),
        sa.Column("permissions_json", sa.JSON(), nullable=False),
        sa.Column("account_identity", sa.String(length=128), nullable=True),
        sa.Column("validated_at", sa.DateTime(), nullable=True),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("credential_id"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user_v1.id"],
            name="fk_exchange_credential_v1_user",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            _UUID_CREDENTIAL, name="ck_exchange_credential_v1_id_canonical_uuid"
        ),
        sa.CheckConstraint(
            "environment IN ('testnet', 'demo', 'live')",
            name="ck_exchange_credential_v1_environment",
        ),
        sa.CheckConstraint(
            "status IN ('pending_validation', 'active', 'invalid', 'revoked')",
            name="ck_exchange_credential_v1_status",
        ),
        sa.CheckConstraint(
            "validation_status IN ('unverified', 'passed', 'failed', 'permissions_unverified')",
            name="ck_exchange_credential_v1_validation_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_exchange_credential_v1_version_positive"),
        sa.CheckConstraint(
            "key_version >= 0 AND secret_version >= 0",
            name="ck_exchange_credential_v1_secret_versions",
        ),
        sa.CheckConstraint(
            "length(trim(exchange)) > 0 AND length(trim(account_label)) > 0",
            name="ck_exchange_credential_v1_identity_nonempty",
        ),
    )
    op.create_index("ix_exchange_credential_v1_user_id", "exchange_credential_v1", ["user_id"])
    op.create_index(
        "ix_exchange_credential_v1_user_status",
        "exchange_credential_v1",
        ["user_id", "status"],
    )
    op.create_index(
        "uq_exchange_credential_v1_active_label",
        "exchange_credential_v1",
        ["user_id", "exchange", "environment", "account_label"],
        unique=True,
        postgresql_where=sa.text(_ACTIVE_CREDENTIALS),
        sqlite_where=sa.text(_ACTIVE_CREDENTIALS),
    )

    op.create_table(
        "exchange_credential_ciphertext_v1",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("credential_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("environment", sa.String(length=16), nullable=False),
        sa.Column("secret_type", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("kms_key_id", sa.String(length=256), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "credential_id", "secret_type", name="uq_exchange_credential_ciphertext_v1_field"
        ),
        sa.ForeignKeyConstraint(
            ["credential_id"],
            ["exchange_credential_v1.credential_id"],
            name="fk_exchange_credential_ciphertext_v1_credential",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "secret_type IN ('api_key', 'api_secret')",
            name="ck_exchange_credential_ciphertext_v1_type",
        ),
        sa.CheckConstraint("version >= 1", name="ck_exchange_credential_ciphertext_v1_version"),
        sa.CheckConstraint(
            "length(ciphertext) > 0", name="ck_exchange_credential_ciphertext_v1_nonempty"
        ),
        sa.CheckConstraint(
            "environment IN ('testnet', 'demo', 'live')",
            name="ck_exchange_credential_ciphertext_v1_environment",
        ),
    )
    op.create_index(
        "ix_exchange_credential_ciphertext_v1_credential_id",
        "exchange_credential_ciphertext_v1",
        ["credential_id"],
    )
    op.create_index(
        "ix_exchange_credential_ciphertext_v1_user",
        "exchange_credential_ciphertext_v1",
        ["user_id", "credential_id"],
    )

    op.create_table(
        "live_authorization_v1",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
        sa.Column("approved_by", sa.String(length=36), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["app_user_v1.id"],
            name="fk_live_authorization_v1_user",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'revoked', 'expired')",
            name="ck_live_authorization_v1_status",
        ),
    )
    op.create_index("uq_live_authorization_v1_user", "live_authorization_v1", ["user_id"], unique=True)

    op.create_table(
        "execution_control_v1",
        sa.Column("scope_key", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=True),
        sa.Column("emergency_disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("updated_by", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("scope_key"),
        sa.CheckConstraint(
            "scope_key = 'global' OR scope_key LIKE 'user:%'",
            name="ck_execution_control_v1_scope",
        ),
    )

    _enable_rls()


def downgrade() -> None:
    _disable_rls()
    op.drop_table("execution_control_v1")
    op.drop_table("live_authorization_v1")
    op.drop_table("exchange_credential_ciphertext_v1")
    op.drop_table("exchange_credential_v1")
    op.drop_table("user_secret_ciphertext_v1")
    op.drop_table("user_mfa_v1")
    op.drop_table("password_reset_v1")
    op.drop_table("auth_audit_event_v1")
    op.drop_table("auth_login_attempt_v1")
    op.drop_table("auth_refresh_token_v1")
    op.drop_table("auth_session_v1")
    op.drop_table("app_user_v1")
