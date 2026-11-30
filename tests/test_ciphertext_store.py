"""Store durável de ciphertext do cofre (B3): persistência, versão e migração.

Cobre o que faltava para homologar o envelope encryption: ciphertext em banco
(não em memória de processo), rotação versionada, ausência de plaintext no
arquivo do banco e bloqueio de downgrade destrutivo.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from config.settings import Settings
from database import CredentialCiphertextV1
from security.credential_vault import (
    CredentialRef,
    UnavailableVault,
    VaultAccessDenied,
    build_vault,
)
from security.envelope_vault import (
    EnvelopeVault,
    SqlCiphertextStore,
    build_sql_ciphertext_store,
)
from security.kms_client import FakeKms

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_REF = CredentialRef(provider="binance", name="api_secret")
_OTHER = CredentialRef(provider="binance", name="api_key")


@pytest.fixture()
def sqlite_url(tmp_path):
    return f"sqlite:///{tmp_path / 'ciphertext.db'}"


@pytest.fixture()
def store(sqlite_url):
    engine = create_engine(sqlite_url, future=True)
    CredentialCiphertextV1.__table__.create(engine)
    from sqlalchemy.orm import sessionmaker

    return SqlCiphertextStore(sessionmaker(bind=engine, expire_on_commit=False)), engine


def test_put_get_version_and_delete_roundtrip(store):
    sql_store, _ = store
    assert sql_store.get(_REF) is None
    assert sql_store.put(_REF, b"blob-v1") == 1
    record = sql_store.get(_REF)
    assert record is not None and record.ciphertext == b"blob-v1" and record.version == 1

    assert sql_store.put(_REF, b"blob-v2") == 2
    record = sql_store.get(_REF)
    assert record is not None and record.ciphertext == b"blob-v2" and record.version == 2
    assert sql_store.count() == 1

    sql_store.put(_OTHER, b"other")
    assert sql_store.count() == 2

    sql_store.delete(_REF)
    assert sql_store.get(_REF) is None
    assert sql_store.count() == 1


def test_store_rejects_empty_ciphertext(store):
    sql_store, _ = store
    with pytest.raises(Exception):
        sql_store.put(_REF, b"")


def test_vault_persists_across_instances_and_rotates(store, sqlite_url):
    _, engine = store
    from sqlalchemy.orm import sessionmaker

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    kms = FakeKms()
    first = EnvelopeVault(kms, SqlCiphertextStore(factory), cache_ttl_seconds=0.0)
    assert first.put(_REF, "s3cr3t-value") == 1
    assert first.resolve(_REF) == "s3cr3t-value"

    # Instância nova, mesmo banco: o segredo sobrevive ao processo.
    second = EnvelopeVault(kms, build_sql_ciphertext_store(sqlite_url), cache_ttl_seconds=0.0)
    assert second.resolve(_REF) == "s3cr3t-value"
    assert second.rotate(_REF, "rotated-value") == 2
    assert second.resolve(_REF) == "rotated-value"

    second.delete(_REF)
    with pytest.raises(VaultAccessDenied):
        second.resolve(_REF)


def test_rotate_requires_existing_credential(store):
    _, engine = store
    from sqlalchemy.orm import sessionmaker

    vault = EnvelopeVault(
        FakeKms(),
        SqlCiphertextStore(sessionmaker(bind=engine, expire_on_commit=False)),
        cache_ttl_seconds=0.0,
    )
    with pytest.raises(VaultAccessDenied):
        vault.rotate(_REF, "value")


def test_database_file_contains_no_plaintext(store, tmp_path):
    sql_store, engine = store
    secret = "binance-secret-do-not-leak"
    vault = EnvelopeVault(FakeKms(), sql_store, cache_ttl_seconds=0.0)
    vault.put(_REF, secret)
    engine.dispose()

    raw = (tmp_path / "ciphertext.db").read_bytes()
    assert secret.encode() not in raw
    assert b"FAKEKMS1" in raw  # só o blob cifrado é persistido


def test_blob_copied_to_another_credential_does_not_decrypt(store):
    sql_store, engine = store
    from sqlalchemy.orm import sessionmaker

    vault = EnvelopeVault(FakeKms(), sql_store, cache_ttl_seconds=0.0)
    vault.put(_REF, "secret-a")
    vault.put(_OTHER, "secret-b")

    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        with session.begin():
            row = session.execute(
                text("SELECT ciphertext FROM credential_ciphertext_v1 WHERE credential = :c"),
                {"c": "api_secret"},
            ).scalar_one()
            session.execute(
                text("UPDATE credential_ciphertext_v1 SET ciphertext = :b WHERE credential = :c"),
                {"b": row, "c": "api_key"},
            )

    fresh = EnvelopeVault(FakeKms(), build_sql_ciphertext_store(str(engine.url)), cache_ttl_seconds=0.0)
    with pytest.raises(Exception):
        fresh.resolve(_OTHER)


def test_migration_creates_table_and_blocks_destructive_downgrade(tmp_path, monkeypatch):
    database_url = f"sqlite:///{tmp_path / 'vault-migration.db'}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("ENABLE_TIMESCALEDB_HYPERTABLES", "false")
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(cfg, "head")

    engine = create_engine(database_url, future=True)
    try:
        with engine.begin() as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'table'")
                )
            }
        assert "credential_ciphertext_v1" in tables

        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO credential_ciphertext_v1 "
                    "(provider, credential, version, ciphertext, created_at, updated_at) "
                    "VALUES ('binance', 'api_secret', 1, :blob, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ),
                {"blob": b"cipher-blob"},
            )
        with pytest.raises(RuntimeError, match="Downgrade blocked"):
            command.downgrade(cfg, "c3f1e2a9b7d4")

        with engine.begin() as connection:
            connection.execute(text("DELETE FROM credential_ciphertext_v1"))
        command.downgrade(cfg, "c3f1e2a9b7d4")
        with engine.connect() as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    text("SELECT name FROM sqlite_master WHERE type = 'table'")
                )
            }
        assert "credential_ciphertext_v1" not in tables
    finally:
        engine.dispose()


def _settings(**overrides):
    base = {
        "CREDENTIAL_VAULT_BACKEND": "aws-kms",
        "CREDENTIAL_VAULT_KMS_KEY_ID": "arn:aws:kms:sa-east-1:1:key/abc",
        "CREDENTIAL_VAULT_KMS_REGION": "sa-east-1",
        "CREDENTIAL_VAULT_STORE_BACKEND": "database",
        "DATABASE_URL": "sqlite:///./data/vault-test.db",
        "ENVIRONMENT": "development",
    }
    base.update(overrides)
    # Settings lê `os.getenv` no import do módulo; por isso a configuração é
    # injetada explicitamente (monkeypatch.setenv não afeta este objeto).
    return Settings(_env_file=None, **base)


def test_build_vault_database_store_requires_url():
    vault = build_vault(_settings(DATABASE_URL=""))
    assert isinstance(vault, UnavailableVault)
    assert "DATABASE_URL" in vault.status()["reason"]


def test_build_vault_refuses_memory_store_in_production():
    vault = build_vault(
        _settings(CREDENTIAL_VAULT_STORE_BACKEND="memory", ENVIRONMENT="production")
    )
    assert isinstance(vault, UnavailableVault)
    assert "memória" in vault.status()["reason"]


def test_build_vault_rejects_unknown_store_backend():
    vault = build_vault(_settings(CREDENTIAL_VAULT_STORE_BACKEND="s3"))
    assert isinstance(vault, UnavailableVault)
    assert "s3" in vault.status()["reason"]


def test_build_vault_without_key_stays_fail_closed():
    vault = build_vault(_settings(CREDENTIAL_VAULT_KMS_KEY_ID=""))
    assert isinstance(vault, UnavailableVault)
    assert "KMS_KEY_ID" in vault.status()["reason"]


def test_build_vault_database_store_fails_closed_until_table_exists(tmp_path):
    """Store durável aponta para o banco configurado; sem migração, falha fechada."""
    url = f"sqlite:///{tmp_path / 'unmigrated.db'}"
    vault = build_vault(_settings(DATABASE_URL=url))
    # Sem tabela, o cofre não pode operar — mas a construção não deve mentir.
    assert vault.backend_name == "aws-kms"
    with pytest.raises(Exception):
        vault.resolve(_REF)
