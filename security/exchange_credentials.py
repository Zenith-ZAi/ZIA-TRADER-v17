"""Credenciais de exchange resolvidas pelo cofre (B2).

Regra de postura (fail-closed):

- Cofre configurado (`CREDENTIAL_VAULT_BACKEND != none`) → a credencial **só**
  pode vir do cofre. Erro de cofre nunca cai para variável de ambiente.
- Cofre não configurado → fallback para `Settings`/env é permitido apenas fora
  de produção/staging, e é reportado como `source="environment"`.
- Em produção/staging sem cofre, a resolução falha: credencial de exchange não
  pode viver em variável de ambiente no ambiente que move dinheiro.

Nenhuma mensagem de erro, `repr` ou `status()` inclui o valor do segredo.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from security.credential_vault import (
    CredentialRef,
    CredentialVault,
    VaultError,
    build_vault,
)

_PRODUCTION_ENVIRONMENTS = {"production", "prod", "staging"}
_API_KEY_NAME = "api_key"
_API_SECRET_NAME = "api_secret"


class ExchangeCredentialsUnavailable(RuntimeError):
    """Credencial de exchange indisponível; mensagens nunca contêm segredo."""


@dataclass(frozen=True)
class ExchangeCredentials:
    """Par de credenciais de exchange com `repr` sem valores."""

    provider: str
    api_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    source: str = "vault"

    def __repr__(self) -> str:  # pragma: no cover - garante ausência de segredo
        return (
            f"ExchangeCredentials(provider={self.provider!r}, source={self.source!r}, "
            f"api_key_present={bool(self.api_key)}, secret_present={bool(self.secret_key)})"
        )

    __str__ = __repr__


def _environment(settings: Any) -> str:
    return str(getattr(settings, "ENVIRONMENT", "development") or "development").strip().lower()


def _vault_configured(settings: Any) -> bool:
    backend = str(getattr(settings, "CREDENTIAL_VAULT_BACKEND", "none") or "none").strip().lower()
    return backend not in {"", "none"}


def _from_vault(vault: CredentialVault, provider: str) -> ExchangeCredentials:
    try:
        api_key = vault.resolve(CredentialRef(provider=provider, name=_API_KEY_NAME))
        secret_key = vault.resolve(CredentialRef(provider=provider, name=_API_SECRET_NAME))
    except VaultError as exc:
        raise ExchangeCredentialsUnavailable(
            f"cofre não forneceu credencial de {provider}: {exc}"
        ) from None
    if not api_key or not secret_key:
        raise ExchangeCredentialsUnavailable(f"cofre devolveu credencial vazia para {provider}")
    return ExchangeCredentials(provider=provider, api_key=api_key, secret_key=secret_key, source="vault")


def _from_environment(settings: Any, provider: str) -> ExchangeCredentials | None:
    api_key = getattr(settings, "BINANCE_API_KEY", None)
    secret_key = getattr(settings, "BINANCE_SECRET_KEY", None)
    if not api_key and not secret_key:
        return None
    if not api_key or not secret_key:
        raise ExchangeCredentialsUnavailable(
            f"credencial de {provider} incompleta no ambiente: api_key e secret_key "
            "devem existir juntas"
        )
    return ExchangeCredentials(
        provider=provider, api_key=str(api_key), secret_key=str(secret_key), source="environment"
    )


def resolve_exchange_credentials(
    settings: Any,
    *,
    provider: str | None = None,
    vault: CredentialVault | None = None,
    required: bool = True,
) -> ExchangeCredentials | None:
    """Resolve credencial de exchange respeitando cofre e ambiente.

    `required=False` permite o caminho público (sem credencial) usado por
    leitura de mercado, mas nunca relaxa as regras de produção.
    """
    provider = str(provider or getattr(settings, "EXCHANGE_CREDENTIAL_PROVIDER", "binance") or "binance").strip().lower()
    environment = _environment(settings)
    source = str(getattr(settings, "EXCHANGE_CREDENTIAL_SOURCE", "auto") or "auto").strip().lower()

    if source not in {"auto", "vault", "environment"}:
        raise ExchangeCredentialsUnavailable(f"EXCHANGE_CREDENTIAL_SOURCE desconhecido: {source}")

    if source == "environment":
        if environment in _PRODUCTION_ENVIRONMENTS:
            raise ExchangeCredentialsUnavailable(
                "credencial de exchange via ambiente é proibida em produção/staging; "
                "configure CREDENTIAL_VAULT_BACKEND=aws-kms"
            )
        credentials = _from_environment(settings, provider)
        if credentials is None and required:
            raise ExchangeCredentialsUnavailable(
                f"credencial de {provider} ausente no ambiente"
            )
        return credentials

    if _vault_configured(settings) or source == "vault":
        active_vault = vault if vault is not None else build_vault(settings)
        return _from_vault(active_vault, provider)

    if environment in _PRODUCTION_ENVIRONMENTS:
        raise ExchangeCredentialsUnavailable(
            "nenhum cofre configurado em produção/staging: credencial de exchange "
            "não pode vir de variável de ambiente (B2/B3)"
        )

    credentials = _from_environment(settings, provider)
    if credentials is None and required:
        raise ExchangeCredentialsUnavailable(f"credencial de {provider} ausente no ambiente")
    return credentials


def describe_exchange_credentials(settings: Any, *, provider: str | None = None) -> dict[str, Any]:
    """Metadados para diagnóstico — nunca inclui valores de credencial."""
    provider = str(provider or getattr(settings, "EXCHANGE_CREDENTIAL_PROVIDER", "binance") or "binance")
    vault_configured = _vault_configured(settings)
    return {
        "provider": provider,
        "source": str(getattr(settings, "EXCHANGE_CREDENTIAL_SOURCE", "auto") or "auto"),
        "vault_configured": vault_configured,
        "environment": _environment(settings),
        "environment_credentials_present": bool(
            getattr(settings, "BINANCE_API_KEY", None) and getattr(settings, "BINANCE_SECRET_KEY", None)
        ),
    }
