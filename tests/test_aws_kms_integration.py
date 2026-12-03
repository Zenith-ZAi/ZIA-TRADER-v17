"""Integracao real com AWS KMS (B3) — gated por credencial.

Sem `ZIA_AWS_KMS_KEY_ID` e credencial AWS na cadeia padrao do boto3, os testes
sao `SKIPPED` de proposito: pular nao aprova B3, apenas registra que a evidencia
externa ainda nao existe (ver `ENGINEERING_BLOCKERS.md`).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database import CredentialCiphertextV1
from security.credential_vault import CredentialRef
from security.envelope_vault import EnvelopeVault, SqlCiphertextStore
from security.kms_client import AwsKmsClient, KmsError

KEY_ID = (os.getenv("ZIA_AWS_KMS_KEY_ID") or "").strip()
REGION = (
    AwsKmsClient.region_from_key_arn(KEY_ID)
    or os.getenv("ZIA_AWS_KMS_REGION")
    or os.getenv("AWS_REGION")
    or ""
).strip()


def _credentials_available() -> bool:
    try:
        import boto3
    except ModuleNotFoundError:
        return False
    return boto3.session.Session(region_name=REGION or None).get_credentials() is not None


pytestmark = pytest.mark.skipif(
    not KEY_ID or not _credentials_available(),
    reason="B3: exige ZIA_AWS_KMS_KEY_ID e credencial AWS real (nenhuma chamada e feita sem isso)",
)


@pytest.fixture()
def kms() -> AwsKmsClient:
    return AwsKmsClient(KEY_ID, region_name=REGION or None)


def test_real_kms_context_binding(kms):
    context = {"provider": "binance", "credential": "api_key"}
    blob = kms.encrypt(b"evidencia-b3", context=context)
    assert kms.decrypt(blob, context=context) == b"evidencia-b3"
    with pytest.raises(KmsError):
        kms.decrypt(blob, context={"provider": "binance", "credential": "api_secret"})


def test_real_kms_envelope_vault_with_durable_store(kms, tmp_path):
    db_path = Path(tmp_path) / "real-kms.db"
    engine = create_engine(f"sqlite:///{db_path}", future=True)
    CredentialCiphertextV1.__table__.create(engine)
    try:
        store = SqlCiphertextStore(sessionmaker(bind=engine, expire_on_commit=False))
        vault = EnvelopeVault(kms, store, cache_ttl_seconds=0.0)
        ref = CredentialRef(provider="binance", name="api_key")
        assert vault.put(ref, "segredo-real-de-teste") == 1
        assert vault.resolve(ref) == "segredo-real-de-teste"
        assert vault.rotate(ref, "segredo-rotacionado") == 2
        assert vault.resolve(ref) == "segredo-rotacionado"
    finally:
        engine.dispose()
    assert b"segredo-real-de-teste" not in db_path.read_bytes()
