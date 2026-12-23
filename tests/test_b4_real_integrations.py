"""B4 real integrations: AWS KMS vault and Binance Spot Testnet.

These tests make real network calls and are skipped unless the credentials are
present (see `docs/ENGINEERING_B4_REAL_INTEGRATIONS.md`). A skip here does NOT
approve the integration; it only records that the external evidence is missing.
Secrets are read from the environment and never printed.
"""
from __future__ import annotations

import json
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from b4_support import (
    PASSWORD,
    create_user,
    login,
    make_auth,
    make_settings,
    make_test_app,
    sqlite_factory_file,
)
from security.exchange_connection_manager import (
    ExchangeConnectionManager,
    ValidationResult,
)
from security.exchange_credentials import ExchangeCredentials
from security.exchange_credential_service import ExchangeCredentialService
from security.kms_client import AwsKmsClient
from security.user_credential_vault import (
    ExchangeSecretContext,
    build_exchange_credential_vault,
)

KMS_KEY_ID = (os.getenv("ZIA_AWS_KMS_KEY_ID") or "").strip()
KMS_REGION = (
    AwsKmsClient.region_from_key_arn(KMS_KEY_ID)
    or os.getenv("ZIA_AWS_KMS_REGION")
    or os.getenv("AWS_REGION")
    or ""
).strip()

TESTNET_KEY = (
    os.getenv("BINANCE_TESTNET_KEY") or os.getenv("BINANCE_API_KEY") or ""
).strip()
TESTNET_SECRET = (
    os.getenv("BINANCE_TESTNET_SECRET") or os.getenv("BINANCE_SECRET_KEY") or ""
).strip()


def _aws_credentials_available() -> bool:
    try:
        import boto3
    except ModuleNotFoundError:  # pragma: no cover - boto3 is a runtime dep
        return False
    return boto3.session.Session(region_name=KMS_REGION or None).get_credentials() is not None


requires_kms = pytest.mark.skipif(
    not KMS_KEY_ID or not _aws_credentials_available(),
    reason="B4: exige ZIA_AWS_KMS_KEY_ID e credencial AWS real (nenhuma chamada sem isso)",
)
requires_testnet = pytest.mark.skipif(
    not TESTNET_KEY or not TESTNET_SECRET,
    reason="B4: exige BINANCE_TESTNET_KEY/SECRET (nenhuma chamada sem isso)",
)


def _kms_settings(**overrides):
    values = {
        "CREDENTIAL_VAULT_BACKEND": "aws-kms",
        "CREDENTIAL_VAULT_KMS_KEY_ID": KMS_KEY_ID,
        "CREDENTIAL_VAULT_KMS_REGION": KMS_REGION or None,
        "CREDENTIAL_VAULT_CACHE_TTL_SECONDS": 0.0,
    }
    values.update(overrides)
    return make_settings(**values)


# ------------------------------------------------------------------- KMS real
@requires_kms
def test_real_kms_exchange_vault_roundtrip_and_context_binding(tmp_path):
    factory = sqlite_factory_file(str(tmp_path / "kms-real.db"))
    settings = _kms_settings()
    vault = build_exchange_credential_vault(settings, factory)
    assert "aws-kms" in repr(vault)

    context = ExchangeSecretContext(
        user_id=str(uuid.uuid4()),
        exchange="binance",
        environment="testnet",
        credential_id=str(uuid.uuid4()),
        secret_type="api_key",
    )
    # The durable store enforces the FK to the credential metadata row, exactly
    # like the service path (metadata first, ciphertext second).
    import database

    with factory() as session:
        with session.begin():
            session.add(
                database.ExchangeCredentialV1(
                    credential_id=context.credential_id,
                    user_id=context.user_id,
                    exchange=context.exchange,
                    environment=context.environment,
                    account_label="kms-real",
                    status="pending_validation",
                    validation_status="unverified",
                    version=1,
                    key_version=1,
                    secret_version=1,
                    permissions_json={},
                )
            )
    assert vault.put(context, "kms-real-secret-value") == 1
    assert vault.resolve(context) == "kms-real-secret-value"

    wrong = ExchangeSecretContext(
        user_id=context.user_id,
        exchange=context.exchange,
        environment=context.environment,
        credential_id=context.credential_id,
        secret_type="api_secret",
    )
    with pytest.raises(Exception):
        vault.resolve(wrong)

    vault.delete(context)


@requires_kms
def test_real_kms_credential_service_end_to_end(tmp_path):
    factory = sqlite_factory_file(str(tmp_path / "kms-service.db"))
    settings = _kms_settings()
    auth = make_auth(settings, factory)
    create_user(auth, "kms-user")
    principal, _tokens = login(auth, "kms-user")
    vault = build_exchange_credential_vault(settings, factory)
    service = ExchangeCredentialService(settings, factory, vault)

    view = service.create(
        principal,
        exchange="binance",
        environment="testnet",
        account_label="kms-real",
        api_key="kms-key-" + uuid.uuid4().hex,
        api_secret="kms-secret-" + uuid.uuid4().hex,
    )
    resolved = service.resolve_for_execution(
        principal.user_id, view.credential_id, environment="testnet", for_validation=True
    )
    assert resolved.credentials.api_key.startswith("kms-key-")
    assert resolved.credentials.secret_key.startswith("kms-secret-")

    # Nothing plaintext in the database file.
    with open(tmp_path / "kms-service.db", "rb") as handle:
        blob = handle.read()
    assert b"kms-key-" not in blob and b"kms-secret-" not in blob

    service.revoke(principal, view.credential_id)


# ------------------------------------------------------- Binance testnet real
@requires_testnet
def test_real_binance_testnet_validation():
    manager = ExchangeConnectionManager(make_settings())
    result = manager.validate(
        exchange="binance",
        environment="testnet",
        credentials=ExchangeCredentials(
            provider="binance", api_key=TESTNET_KEY, secret_key=TESTNET_SECRET
        ),
    )
    assert isinstance(result, ValidationResult)
    assert result.passed is True, (result.status, result.error_code, result.http_status)
    assert result.http_status == 200
    assert result.account_identity
    assert TESTNET_KEY not in repr(result)


@requires_testnet
def test_real_binance_testnet_rejects_wrong_key():
    manager = ExchangeConnectionManager(make_settings())
    result = manager.validate(
        exchange="binance",
        environment="testnet",
        credentials=ExchangeCredentials(
            provider="binance",
            api_key="invalid" + uuid.uuid4().hex,
            secret_key="invalid" + uuid.uuid4().hex,
        ),
    )
    assert result.passed is False
    assert result.http_status in {400, 401}


# --------------------------------------------- full stack: API + KMS + testnet
@requires_kms
@requires_testnet
def test_real_full_stack_create_and_validate_credential(tmp_path, monkeypatch):
    settings = _kms_settings()
    factory = sqlite_factory_file(str(tmp_path / "full-stack.db"))
    auth = make_auth(settings, factory)
    create_user(auth, "real-user")
    app = make_test_app(settings, factory, monkeypatch)
    with TestClient(app) as client:
        app.state.auth_service = auth
        # Keep the real KMS vault and the real HTTP connection manager built by
        # the lifespan; only auth is injected to reuse the created user.
        assert app.state.credential_service is not None
        assert "aws-kms" in repr(app.state.credential_service._vault)

        principal, tokens = login(auth, "real-user")
        headers = {"Authorization": f"Bearer {tokens.access_token}"}
        created = client.post(
            "/exchange-credentials",
            json={
                "exchange": "binance",
                "environment": "testnet",
                "account_label": "real-testnet",
                "api_key": TESTNET_KEY,
                "api_secret": TESTNET_SECRET,
            },
            headers=headers,
        )
        assert created.status_code == 201, created.text
        credential = created.json()
        assert TESTNET_KEY not in json.dumps(credential)

        validated = client.post(
            f"/exchange-credentials/{credential['credential_id']}/validate",
            headers=headers,
        )
        assert validated.status_code == 200, validated.text
        body = validated.json()
        assert body["validation"]["passed"] is True, body
        assert body["credential"]["status"] == "active"
        assert body["credential"]["validation_status"] == "passed"
        assert body["credential"]["account_identity"]

        listed = client.get("/exchange-credentials", headers=headers)
        assert listed.status_code == 200
        assert listed.json()[0]["status"] == "active"

        revoked = client.delete(
            f"/exchange-credentials/{credential['credential_id']}", headers=headers
        )
        assert revoked.status_code == 200
