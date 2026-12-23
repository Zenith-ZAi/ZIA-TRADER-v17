"""User-scoped exchange credential vault (B4).

Encryption context (exact match on decrypt):

    {user_id, exchange, environment, credential_id, secret_type}

`secret_type` is `api_key` or `api_secret`, which prevents swapping the two
blobs. The durable store writes only to `exchange_credential_ciphertext_v1`; the
metadata row is verified in the same transaction so a ciphertext cannot be
attached to another owner/environment.

Production refuses the in-memory store; the builder fails closed when KMS is not
configured. No fallback to environment variables exists in this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from security.credential_vault import VaultError, VaultUnavailable
from security.db_scope import apply_user_scope
from security.kms_client import AwsKmsClient
from security.scoped_cipher import (
    CiphertextRecord,
    ScopedEnvelopeVault,
    context_from,
)

_SECRET_TYPES = frozenset({"api_key", "api_secret"})
_ENVIRONMENTS = frozenset({"testnet", "demo", "live"})
_PRODUCTION = {"production", "prod", "staging"}


@dataclass(frozen=True)
class ExchangeSecretContext:
    user_id: str
    exchange: str
    environment: str
    credential_id: str
    secret_type: str

    def __post_init__(self) -> None:
        for name in ("user_id", "exchange", "environment", "credential_id", "secret_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"contexto de credencial exige {name}")
            if value != value.strip():
                raise ValueError(f"{name} não pode ter espaços nas bordas")
        if self.environment not in _ENVIRONMENTS:
            raise ValueError("environment deve ser testnet, demo ou live")
        if self.secret_type not in _SECRET_TYPES:
            raise ValueError("secret_type deve ser api_key ou api_secret")

    def as_dict(self) -> dict[str, str]:
        return {
            "user_id": self.user_id,
            "exchange": self.exchange,
            "environment": self.environment,
            "credential_id": self.credential_id,
            "secret_type": self.secret_type,
        }


def _context_from_fields(fields: Mapping[str, str]) -> ExchangeSecretContext:
    context = context_from(fields)
    return ExchangeSecretContext(
        user_id=context.get("user_id", ""),
        exchange=context.get("exchange", ""),
        environment=context.get("environment", ""),
        credential_id=context.get("credential_id", ""),
        secret_type=context.get("secret_type", ""),
    )


class SqlExchangeCiphertextStore:
    """Durable store keyed by the full credential context (RLS-aware)."""

    def __init__(
        self,
        session_factory: Callable[[], Session] | sessionmaker[Session],
        *,
        key_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._key_id = key_id

    @staticmethod
    def _model():
        from database import ExchangeCredentialCiphertextV1  # import tardio

        return ExchangeCredentialCiphertextV1

    @staticmethod
    def _metadata_model():
        from database import ExchangeCredentialV1  # import tardio

        return ExchangeCredentialV1

    def _run(self, session: Any | None, operation, user_id: str):
        if session is not None:
            apply_user_scope(session, user_id)
            return operation(session)
        with self._session_factory() as owned:
            with owned.begin():
                apply_user_scope(owned, user_id)
                return operation(owned)

    def get(
        self, fields: Mapping[str, str], *, session: Any | None = None
    ) -> CiphertextRecord | None:
        context = _context_from_fields(fields)
        model = self._model()

        def operation(active: Session) -> CiphertextRecord | None:
            row = active.execute(
                select(model).where(
                    model.credential_id == context.credential_id,
                    model.user_id == context.user_id,
                    model.secret_type == context.secret_type,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            return CiphertextRecord(ciphertext=bytes(row.ciphertext), version=int(row.version))

        return self._run(session, operation, context.user_id)

    def put(
        self,
        fields: Mapping[str, str],
        ciphertext: bytes,
        *,
        session: Any | None = None,
    ) -> int:
        if not isinstance(ciphertext, (bytes, bytearray)) or not ciphertext:
            raise VaultError("ciphertext vazio não pode ser persistido")
        context = _context_from_fields(fields)
        model = self._model()
        metadata_model = self._metadata_model()
        payload = bytes(ciphertext)

        def operation(active: Session) -> int:
            metadata = active.execute(
                select(metadata_model)
                .where(
                    metadata_model.credential_id == context.credential_id,
                    metadata_model.user_id == context.user_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if metadata is None:
                raise VaultError("metadados da credencial ausentes ou de outro usuário")
            if (
                str(metadata.exchange) != context.exchange
                or str(metadata.environment) != context.environment
            ):
                raise VaultError("contexto não corresponde aos metadados da credencial")
            row = active.execute(
                select(model)
                .where(
                    model.credential_id == context.credential_id,
                    model.secret_type == context.secret_type,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                active.add(
                    model(
                        credential_id=context.credential_id,
                        user_id=context.user_id,
                        exchange=context.exchange,
                        environment=context.environment,
                        secret_type=context.secret_type,
                        version=1,
                        ciphertext=payload,
                        kms_key_id=self._key_id,
                    )
                )
                active.flush()
                return 1
            row.version = int(row.version) + 1
            row.ciphertext = payload
            row.kms_key_id = self._key_id
            row.user_id = context.user_id
            row.exchange = context.exchange
            row.environment = context.environment
            active.flush()
            return int(row.version)

        for attempt in range(2):
            try:
                return self._run(session, operation, context.user_id)
            except IntegrityError:
                if session is not None or attempt == 1:
                    raise VaultError("conflito ao persistir ciphertext da credencial") from None
        raise VaultError("falha ao persistir ciphertext da credencial")  # pragma: no cover

    def delete(self, fields: Mapping[str, str], *, session: Any | None = None) -> None:
        context = _context_from_fields(fields)
        model = self._model()

        def operation(active: Session) -> None:
            row = active.execute(
                select(model).where(
                    model.credential_id == context.credential_id,
                    model.user_id == context.user_id,
                    model.secret_type == context.secret_type,
                )
            ).scalar_one_or_none()
            if row is not None:
                active.delete(row)

        self._run(session, operation, context.user_id)


class ExchangeCredentialVault:
    """Facade over `ScopedEnvelopeVault` for exchange secrets."""

    def __init__(self, cipher: ScopedEnvelopeVault) -> None:
        self._cipher = cipher

    def put(
        self, context: ExchangeSecretContext, secret: str, *, session: Any | None = None
    ) -> int:
        return self._cipher.put(context.as_dict(), secret, session=session)

    def resolve(self, context: ExchangeSecretContext, *, session: Any | None = None) -> str:
        return self._cipher.resolve(context.as_dict(), session=session)

    def delete(self, context: ExchangeSecretContext, *, session: Any | None = None) -> None:
        self._cipher.delete(context.as_dict(), session=session)

    def __repr__(self) -> str:  # pragma: no cover
        return "ExchangeCredentialVault(backend='aws-kms')"


class UnavailableExchangeCredentialVault:
    """Fail-closed vault used when KMS/store is not configured."""

    def __init__(self, reason: str) -> None:
        self._reason = str(reason)

    def _fail(self) -> None:
        raise VaultUnavailable(f"cofre de credenciais indisponível: {self._reason}")

    def put(self, *args: Any, **kwargs: Any) -> int:
        self._fail()

    def resolve(self, *args: Any, **kwargs: Any) -> str:
        self._fail()

    def delete(self, *args: Any, **kwargs: Any) -> None:
        self._fail()

    def __repr__(self) -> str:  # pragma: no cover
        return f"UnavailableExchangeCredentialVault(reason={self._reason!r})"


def build_exchange_credential_vault(settings: Any, session_factory: Any) -> Any:
    """Build the B4 vault from settings, refusing unsafe configurations."""
    backend = str(getattr(settings, "CREDENTIAL_VAULT_BACKEND", "none") or "none").strip().lower()
    if backend in {"", "none"}:
        return UnavailableExchangeCredentialVault(
            "CREDENTIAL_VAULT_BACKEND não configurado (B4 exige aws-kms)"
        )
    if backend not in {"aws-kms", "aws_kms"}:
        return UnavailableExchangeCredentialVault(
            f"backend de cofre não suportado para credenciais B4: {backend}"
        )
    key_id = str(getattr(settings, "CREDENTIAL_VAULT_KMS_KEY_ID", "") or "")
    try:
        kms = AwsKmsClient(
            key_id, region_name=getattr(settings, "CREDENTIAL_VAULT_KMS_REGION", None)
        )
    except VaultUnavailable as exc:
        return UnavailableExchangeCredentialVault(str(exc))
    store = SqlExchangeCiphertextStore(session_factory, key_id=key_id or None)
    cipher = ScopedEnvelopeVault(
        kms,
        store,
        cache_ttl_seconds=float(getattr(settings, "CREDENTIAL_VAULT_CACHE_TTL_SECONDS", 30.0)),
    )
    return ExchangeCredentialVault(cipher)
