"""Interface de cofre de credenciais — fail-closed por padrão (bloqueio B3).

Estado: **interface e postura de segurança apenas**. Não há backend KMS
homologado, portanto nenhuma credencial de produção pode ser resolvida por este
módulo. O default `none` recusa toda resolução; `kms` também recusa enquanto não
houver implementação auditada. O backend `memory-test` existe exclusivamente
para testes e se recusa a operar em produção/staging.

Princípios aplicados (zero-trust):

- Nenhum segredo em `repr`, log, exceção ou payload de `status()`.
- Falha fechada: backend ausente/desconhecido/indisponível levanta
  `VaultUnavailable`, nunca retorna `None` ou string vazia.
- Privilégio mínimo: `resolve` recebe apenas a referência (`provider`, `name`);
  quem consome não escolhe backend nem caminho de arquivo.
- O módulo não é importado pelo caminho de execução ainda; a integração com
  `execution/` depende da homologação do backend (B3).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol, runtime_checkable

_PRODUCTION_ENVIRONMENTS = {"production", "prod", "staging"}


class VaultError(RuntimeError):
    """Erro base do cofre; mensagens nunca incluem o valor do segredo."""


class VaultUnavailable(VaultError):
    """Backend ausente, não homologado ou indisponível (fail-closed)."""


class VaultAccessDenied(VaultError):
    """Credencial inexistente para a referência informada."""


@dataclass(frozen=True, slots=True)
class CredentialRef:
    """Referência opaca a uma credencial; nunca contém o valor."""

    provider: str
    name: str

    def __post_init__(self) -> None:
        for field_name in ("provider", "name"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"credential ref {field_name} deve ser texto não vazio")
            if value != value.strip():
                raise ValueError(f"credential ref {field_name} não pode ter espaços nas bordas")

    def __str__(self) -> str:
        return f"{self.provider}:{self.name}"


@runtime_checkable
class CredentialVault(Protocol):
    """Contrato mínimo; implementações não podem expor valores fora de `resolve`."""

    def resolve(self, ref: CredentialRef) -> str: ...

    def status(self) -> dict[str, Any]: ...


class UnavailableVault:
    """Backend neutro que recusa toda resolução."""

    def __init__(self, reason: str) -> None:
        self._reason = str(reason)

    def resolve(self, ref: CredentialRef) -> str:
        raise VaultUnavailable(f"cofre indisponível: {self._reason}")

    def status(self) -> dict[str, Any]:
        return {"backend": "none", "available": False, "reason": self._reason}


class InMemoryVault:
    """Backend de teste com opt-in explícito; proibido fora de desenvolvimento."""

    backend_name = "memory-test"

    def __init__(
        self,
        *,
        allow_insecure_test_backend: bool,
        environment: str,
        secrets: Mapping[str, str] | None = None,
    ) -> None:
        if not allow_insecure_test_backend:
            raise VaultUnavailable(
                "backend memory-test exige CREDENTIAL_VAULT_ALLOW_INSECURE_TEST_BACKEND=true"
            )
        if str(environment).strip().lower() in _PRODUCTION_ENVIRONMENTS:
            raise VaultUnavailable("backend memory-test é proibido em produção/staging")
        self._secrets = {str(key): str(value) for key, value in (secrets or {}).items()}

    def resolve(self, ref: CredentialRef) -> str:
        try:
            return self._secrets[str(ref)]
        except KeyError:
            raise VaultAccessDenied(f"credencial ausente: {ref}") from None

    def status(self) -> dict[str, Any]:
        # Contagem apenas; nenhum nome ou valor de credencial é exposto.
        return {"backend": self.backend_name, "available": True, "entries": len(self._secrets)}

    def __repr__(self) -> str:  # pragma: no cover - garante ausência de segredo
        return f"InMemoryVault(entries={len(self._secrets)})"


def build_vault(settings: Any) -> CredentialVault:
    """Constrói o cofre a partir da configuração, sempre fail-closed."""
    backend = str(getattr(settings, "CREDENTIAL_VAULT_BACKEND", "none") or "none").strip().lower()
    if backend in {"", "none"}:
        return UnavailableVault("CREDENTIAL_VAULT_BACKEND não configurado (B3)")
    if backend in {"aws-kms", "aws_kms"}:
        # Import tardio: evita ciclo (kms_client importa VaultUnavailable daqui).
        from security.envelope_vault import (
            EnvelopeVault,
            InMemoryCiphertextStore,
            build_sql_ciphertext_store,
        )
        from security.kms_client import AwsKmsClient

        store_backend = str(
            getattr(settings, "CREDENTIAL_VAULT_STORE_BACKEND", "database") or "database"
        ).strip().lower()
        environment = str(getattr(settings, "ENVIRONMENT", "development")).strip().lower()
        key_id = str(getattr(settings, "CREDENTIAL_VAULT_KMS_KEY_ID", "") or "")
        if store_backend in {"database", "sql", "postgres", "postgresql"}:
            database_url = str(getattr(settings, "DATABASE_URL", "") or "").strip()
            if not database_url:
                return UnavailableVault(
                    "CREDENTIAL_VAULT_STORE_BACKEND=database exige DATABASE_URL (B3)"
                )
            try:
                store = build_sql_ciphertext_store(database_url, key_id=key_id or None)
            except Exception as exc:  # noqa: BLE001 - URL inválida é fail-closed
                return UnavailableVault(
                    f"store de ciphertext indisponível ({type(exc).__name__})"
                )
        elif store_backend in {"memory", "memory-test"}:
            if environment in _PRODUCTION_ENVIRONMENTS:
                return UnavailableVault(
                    "store de ciphertext em memória é proibido em produção/staging (B3)"
                )
            store = InMemoryCiphertextStore()
        else:
            return UnavailableVault(
                f"CREDENTIAL_VAULT_STORE_BACKEND desconhecido: {store_backend}"
            )
        try:
            kms = AwsKmsClient(
                key_id,
                region_name=getattr(settings, "CREDENTIAL_VAULT_KMS_REGION", None),
            )
        except VaultUnavailable as exc:
            # Sem chave configurada ou sem boto3: falha fechada, sem fallback.
            return UnavailableVault(str(exc))
        return EnvelopeVault(
            kms,
            store,
            cache_ttl_seconds=float(getattr(settings, "CREDENTIAL_VAULT_CACHE_TTL_SECONDS", 30.0)),
        )
    if backend == "kms":
        return UnavailableVault(
            "backend 'kms' genérico não é suportado; use CREDENTIAL_VAULT_BACKEND=aws-kms (B3)"
        )
    if backend == InMemoryVault.backend_name:
        return InMemoryVault(
            allow_insecure_test_backend=bool(
                getattr(settings, "CREDENTIAL_VAULT_ALLOW_INSECURE_TEST_BACKEND", False)
            ),
            environment=str(getattr(settings, "ENVIRONMENT", "development")),
        )
    return UnavailableVault(f"backend de cofre desconhecido: {backend}")
