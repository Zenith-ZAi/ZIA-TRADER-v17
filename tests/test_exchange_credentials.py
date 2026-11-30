"""Credenciais de exchange via cofre (B2): fail-closed e sem vazamento.

O que estes testes fixam:

- cofre configurado manda; erro de cofre nunca cai para variável de ambiente;
- produção/staging sem cofre recusa credencial de ambiente;
- desenvolvimento mantém o caminho de env, explicitamente rotulado;
- nenhum valor aparece em `repr`, `str` ou mensagem de erro.
"""
from __future__ import annotations

import pytest

from config.settings import Settings
from execution.binance_adapter import BinanceAdapterError, BinanceSpotAdapter
from execution.market_connector import CCXTAdapter, MarketConnectorError
from security.credential_vault import CredentialRef, VaultAccessDenied, VaultError
from security.exchange_credentials import (
    ExchangeCredentials,
    ExchangeCredentialsUnavailable,
    describe_exchange_credentials,
    resolve_exchange_credentials,
)

_SECRET = "super-secret-value-123"
_KEY = "public-api-key-456"


class _Vault:
    backend_name = "aws-kms"

    def __init__(self, values: dict[CredentialRef, str] | None = None, *, error: bool = False) -> None:
        self._values = values or {}
        self._error = error
        self.calls: list[CredentialRef] = []

    def resolve(self, ref: CredentialRef) -> str:
        self.calls.append(ref)
        if self._error:
            raise VaultError(f"cofre indisponível para {ref}")
        try:
            return self._values[ref]
        except KeyError:
            raise VaultAccessDenied(f"credencial ausente: {ref}") from None

    def status(self) -> dict:
        return {"backend": self.backend_name, "available": True}


def _vault_values() -> dict[CredentialRef, str]:
    return {
        CredentialRef(provider="binance", name="api_key"): _KEY,
        CredentialRef(provider="binance", name="api_secret"): _SECRET,
    }


def _dev_settings(**overrides) -> Settings:
    values = {
        "ENVIRONMENT": "development",
        "BINANCE_API_KEY": _KEY,
        "BINANCE_SECRET_KEY": _SECRET,
        "CREDENTIAL_VAULT_BACKEND": "none",
        "DATABASE_URL": "sqlite:///./data/zia_trader.db",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_development_uses_environment_and_labels_the_source():
    credentials = resolve_exchange_credentials(_dev_settings())
    assert credentials is not None
    assert credentials.source == "environment"
    assert credentials.api_key == _KEY and credentials.secret_key == _SECRET


def test_production_without_vault_refuses_environment_credentials():
    with pytest.raises(ExchangeCredentialsUnavailable) as excinfo:
        resolve_exchange_credentials(_dev_settings(ENVIRONMENT="production"))
    assert "produção" in str(excinfo.value) or "cofre" in str(excinfo.value)
    assert _SECRET not in str(excinfo.value)


def test_production_with_explicit_environment_source_is_refused():
    with pytest.raises(ExchangeCredentialsUnavailable):
        resolve_exchange_credentials(
            _dev_settings(ENVIRONMENT="production", EXCHANGE_CREDENTIAL_SOURCE="environment")
        )


def test_vault_takes_precedence_over_environment():
    settings = _dev_settings(CREDENTIAL_VAULT_BACKEND="aws-kms")
    vault = _Vault(_vault_values())
    credentials = resolve_exchange_credentials(settings, vault=vault)
    assert credentials is not None
    assert credentials.source == "vault"
    assert credentials.api_key == _KEY
    assert len(vault.calls) == 2


def test_vault_error_never_falls_back_to_environment():
    settings = _dev_settings(CREDENTIAL_VAULT_BACKEND="aws-kms")
    vault = _Vault(error=True)
    with pytest.raises(ExchangeCredentialsUnavailable) as excinfo:
        resolve_exchange_credentials(settings, vault=vault)
    message = str(excinfo.value)
    assert _SECRET not in message and _KEY not in message


def test_vault_missing_secret_is_fail_closed():
    settings = _dev_settings(CREDENTIAL_VAULT_BACKEND="aws-kms")
    partial = {CredentialRef(provider="binance", name="api_key"): _KEY}
    with pytest.raises(ExchangeCredentialsUnavailable):
        resolve_exchange_credentials(settings, vault=_Vault(partial))


def test_incomplete_environment_credentials_are_rejected():
    with pytest.raises(ExchangeCredentialsUnavailable):
        resolve_exchange_credentials(_dev_settings(BINANCE_SECRET_KEY=""))


def test_optional_resolution_returns_none_without_any_credential():
    settings = _dev_settings(BINANCE_API_KEY=None, BINANCE_SECRET_KEY=None)
    assert resolve_exchange_credentials(settings, required=False) is None
    with pytest.raises(ExchangeCredentialsUnavailable):
        resolve_exchange_credentials(settings)


def test_unknown_source_is_rejected():
    with pytest.raises(ExchangeCredentialsUnavailable):
        resolve_exchange_credentials(_dev_settings(EXCHANGE_CREDENTIAL_SOURCE="file"))


def test_repr_and_status_never_expose_values():
    credentials = ExchangeCredentials(provider="binance", api_key=_KEY, secret_key=_SECRET)
    assert _KEY not in repr(credentials) and _SECRET not in repr(credentials)
    assert _KEY not in str(credentials) and _SECRET not in str(credentials)
    described = describe_exchange_credentials(_dev_settings())
    assert _KEY not in str(described) and _SECRET not in str(described)


def test_binance_adapter_accepts_credentials_from_vault():
    settings = _dev_settings(
        CREDENTIAL_VAULT_BACKEND="none",
        BINANCE_MODE="testnet",
        BINANCE_BASE_URL="https://testnet.binance.vision/api",
    )
    credentials = ExchangeCredentials(
        provider="binance", api_key="vault-key", secret_key="vault-secret", source="vault"
    )
    adapter = BinanceSpotAdapter(settings, credentials=credentials)
    assert adapter.api_key == "vault-key"
    assert adapter.secret_key == "vault-secret"
    assert "vault-secret" not in repr(adapter.credentials)


def test_binance_adapter_maps_vault_failure_to_adapter_error():
    settings = _dev_settings(CREDENTIAL_VAULT_BACKEND="aws-kms")
    with pytest.raises(BinanceAdapterError):
        BinanceSpotAdapter(settings)


def test_production_startup_requires_vault_for_exchange_credentials():
    from config.startup_validation import production_configuration_errors

    settings = _dev_settings(ENVIRONMENT="production", BINANCE_MODE="testnet")
    errors = production_configuration_errors(settings)
    assert any("CREDENTIAL_VAULT_BACKEND" in item for item in errors)

    with_vault = _dev_settings(
        ENVIRONMENT="production",
        BINANCE_MODE="testnet",
        CREDENTIAL_VAULT_BACKEND="aws-kms",
        CREDENTIAL_VAULT_KMS_KEY_ID="arn:aws:kms:sa-east-1:1:key/abc",
    )
    errors = production_configuration_errors(with_vault)
    assert not any("CREDENTIAL_VAULT_BACKEND" in item for item in errors)


def test_production_startup_rejects_environment_credential_source():
    from config.startup_validation import production_configuration_errors

    settings = _dev_settings(
        ENVIRONMENT="production",
        BINANCE_MODE="testnet",
        CREDENTIAL_VAULT_BACKEND="aws-kms",
        CREDENTIAL_VAULT_KMS_KEY_ID="arn:aws:kms:sa-east-1:1:key/abc",
        EXCHANGE_CREDENTIAL_SOURCE="environment",
    )
    errors = production_configuration_errors(settings)
    assert any("EXCHANGE_CREDENTIAL_SOURCE" in item for item in errors)


def test_simulated_mode_does_not_require_vault():
    from config.startup_validation import production_configuration_errors

    settings = _dev_settings(ENVIRONMENT="production", BINANCE_MODE="simulated")
    errors = production_configuration_errors(settings)
    assert not any("CREDENTIAL_VAULT_BACKEND" in item for item in errors)


def test_ccxt_adapter_returns_no_credentials_for_public_access():
    adapter = CCXTAdapter(_dev_settings(BINANCE_API_KEY=None, BINANCE_SECRET_KEY=None))
    assert adapter._credential_pair() == (None, None)


def test_ccxt_adapter_maps_vault_failure():
    adapter = CCXTAdapter(_dev_settings(CREDENTIAL_VAULT_BACKEND="aws-kms"))
    with pytest.raises(MarketConnectorError):
        adapter._credential_pair()
