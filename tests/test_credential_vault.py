"""Cofre de credenciais (B3): postura fail-closed e ausência de vazamento.

Nenhum backend KMS é homologado; estes testes garantem que a ausência de cofre
recusa a resolução em vez de cair para variável de ambiente silenciosamente.
"""
from __future__ import annotations

import pytest

from config.settings import Settings
from security.credential_vault import (
    CredentialRef,
    InMemoryVault,
    UnavailableVault,
    VaultAccessDenied,
    VaultUnavailable,
    build_vault,
)

_REF = CredentialRef(provider="binance", name="api_key")


def _settings(monkeypatch, tmp_path, **env: str) -> Settings:
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'vault.db'}")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


def test_default_backend_refuses_every_resolution(monkeypatch, tmp_path):
    settings = _settings(monkeypatch, tmp_path)
    assert settings.CREDENTIAL_VAULT_BACKEND == "none"
    vault = build_vault(settings)
    assert isinstance(vault, UnavailableVault)
    assert vault.status()["available"] is False
    with pytest.raises(VaultUnavailable):
        vault.resolve(_REF)


def test_generic_kms_backend_requires_explicit_aws_kms(monkeypatch, tmp_path):
    settings = _settings(monkeypatch, tmp_path, CREDENTIAL_VAULT_BACKEND="kms")
    vault = build_vault(settings)
    assert vault.status()["available"] is False
    with pytest.raises(VaultUnavailable, match="aws-kms"):
        vault.resolve(_REF)


def test_unknown_backend_fails_closed(monkeypatch, tmp_path):
    settings = _settings(monkeypatch, tmp_path, CREDENTIAL_VAULT_BACKEND="vault-of-doom")
    with pytest.raises(VaultUnavailable, match="desconhecido"):
        vault = build_vault(settings)
        vault.resolve(_REF)


def test_test_backend_requires_explicit_opt_in(monkeypatch, tmp_path):
    settings = _settings(monkeypatch, tmp_path, CREDENTIAL_VAULT_BACKEND="memory-test")
    with pytest.raises(VaultUnavailable, match="ALLOW_INSECURE_TEST_BACKEND"):
        build_vault(settings)


def test_test_backend_is_refused_in_production(monkeypatch, tmp_path):
    settings = _settings(
        monkeypatch,
        tmp_path,
        CREDENTIAL_VAULT_BACKEND="memory-test",
        CREDENTIAL_VAULT_ALLOW_INSECURE_TEST_BACKEND="true",
        ENVIRONMENT="production",
    )
    with pytest.raises(VaultUnavailable, match="proibido"):
        build_vault(settings)


def test_opted_in_test_backend_never_leaks_secret_values():
    vault = InMemoryVault(
        allow_insecure_test_backend=True,
        environment="development",
        secrets={"binance:api_key": "super-secret-value"},
    )
    assert vault.resolve(_REF) == "super-secret-value"
    assert "super-secret-value" not in repr(vault)
    assert "super-secret-value" not in str(vault.status())
    with pytest.raises(VaultAccessDenied) as excinfo:
        vault.resolve(CredentialRef(provider="binance", name="missing"))
    assert "super-secret-value" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize(
    "provider,name",
    [("", "api_key"), ("binance", "  "), (" binance", "api_key"), ("binance", "api_key ")],
)
def test_credential_ref_rejects_empty_or_padded_identity(provider, name):
    with pytest.raises(ValueError):
        CredentialRef(provider=provider, name=name)
