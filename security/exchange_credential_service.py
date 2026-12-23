"""Per-user exchange credential service (B4).

Rules enforced here (backend is the authority):

- Every operation is scoped to the authenticated `user_id`; admin operations on
  another user require the target `user_id` explicitly and are scoped with RLS
  to that user (there is no "list every user" query under FORCE RLS).
- Secrets are written only to the KMS-backed vault, inside the same transaction
  as the metadata row. Plaintext never touches the database, logs or reprs.
- Updates use optimistic concurrency (`expected_version`); a stale client gets
  `Conflict` instead of overwriting a newer credential.
- Revocation deletes the ciphertexts and keeps the metadata row for audit.
- Live credentials require an admin actor, `EXCHANGE_LIVE_CONNECTION_ENABLED`
  and `LIVE_RISK_CONFIG_APPROVED`; otherwise the request is refused. Even with
  that, live use is gated by `execution.live_gate` at execution time.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from database import (
    AuthAuditEventV1,
    ExchangeCredentialV1,
    utc_now,
)
from security.db_scope import apply_user_scope
from security.exchange_credentials import ExchangeCredentials
from security.identity import AuthError, AuthenticatedUser, Conflict, NotFound, _roles_for
from security.user_credential_vault import ExchangeSecretContext

_ENVIRONMENTS = frozenset({"testnet", "demo", "live"})
_STATUSES = frozenset({"pending_validation", "active", "invalid", "revoked"})
_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@-]{1,63}$")
_EXCHANGE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_MIN_SECRET = 8
_MAX_SECRET = 512


class CredentialError(AuthError):
    """Erro genérico de credencial de exchange (mensagem sem segredo)."""


class CredentialForbidden(CredentialError):
    """Usuário não pode executar a operação."""

    code = "credential_forbidden"
    status_code = 403


class CredentialValidationError(CredentialError):
    """Dados de entrada inválidos."""


class CredentialUnavailable(CredentialError):
    """Credencial não pode ser usada (revogada, não validada, ambiente errado)."""


@dataclass(frozen=True)
class CredentialView:
    """Metadados públicos de uma credencial (nunca inclui segredo)."""

    credential_id: str
    user_id: str
    exchange: str
    environment: str
    account_label: str
    status: str
    validation_status: str
    version: int
    key_version: int
    secret_version: int
    permissions: tuple[str, ...] = ()
    account_identity: str | None = None
    validated_at: datetime | None = None
    last_error_code: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    revoked_at: datetime | None = None

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"CredentialView(id={self.credential_id!r}, user={self.user_id!r}, "
            f"exchange={self.exchange!r}, env={self.environment!r}, "
            f"status={self.status!r})"
        )


@dataclass(frozen=True)
class ResolvedCredential:
    """Plaintext credential pair for backend use only; never serialized."""

    credential_id: str
    user_id: str
    exchange: str
    environment: str
    credentials: ExchangeCredentials = field(repr=False)
    version: int = 1

    def __repr__(self) -> str:  # pragma: no cover
        return (
            f"ResolvedCredential(id={self.credential_id!r}, user={self.user_id!r}, "
            f"exchange={self.exchange!r}, env={self.environment!r})"
        )

    __str__ = __repr__


def _normalize_environment(value: str) -> str:
    text = str(value or "").strip().lower()
    if text not in _ENVIRONMENTS:
        raise CredentialValidationError("environment deve ser testnet, demo ou live")
    return text


def _normalize_label(value: str) -> str:
    text = str(value or "").strip()
    if not _LABEL_RE.match(text):
        raise CredentialValidationError(
            "rótulo deve ter 2-64 caracteres alfanuméricos (espaço, . _ @ - permitidos)"
        )
    return text


def _normalize_exchange(value: str) -> str:
    text = str(value or "").strip().lower()
    if not _EXCHANGE_RE.match(text):
        raise CredentialValidationError("exchange inválido")
    return text


def _validate_secret(value: str, name: str) -> str:
    if not isinstance(value, str):
        raise CredentialValidationError(f"{name} deve ser texto")
    text = value.strip()
    if len(text) < _MIN_SECRET or len(text) > _MAX_SECRET:
        raise CredentialValidationError(f"{name} deve ter {_MIN_SECRET}-{_MAX_SECRET} caracteres")
    if any(ord(ch) < 32 for ch in text):
        raise CredentialValidationError(f"{name} contém caracteres de controle")
    if any(ch.isspace() for ch in text):
        raise CredentialValidationError(f"{name} não pode conter espaços")
    return text


def _roles(user: AuthenticatedUser) -> set[str]:
    return set(user.roles or ())


def _is_admin(user: AuthenticatedUser) -> bool:
    return "admin" in _roles(user)


class ExchangeCredentialService:
    """CRUD and resolution of per-user exchange credentials."""

    def __init__(
        self,
        settings: Any,
        session_factory: Callable[[], Session],
        vault: Any,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._vault = vault

    # ------------------------------------------------------------- helpers
    @property
    def supported_exchanges(self) -> frozenset[str]:
        provider = str(getattr(self._settings, "EXCHANGE_CREDENTIAL_PROVIDER", "binance"))
        return frozenset({provider.strip().lower() or "binance"})

    def _live_allowed(self) -> bool:
        return bool(
            getattr(self._settings, "EXCHANGE_LIVE_CONNECTION_ENABLED", False)
            and getattr(self._settings, "LIVE_RISK_CONFIG_APPROVED", False)
        )

    def _check_owner(self, actor: AuthenticatedUser, user_id: str) -> None:
        if str(actor.user_id) == str(user_id):
            return
        if not _is_admin(actor):
            # Do not reveal whether the credential exists.
            raise NotFound("credencial não encontrada")

    def _view(self, row: ExchangeCredentialV1) -> CredentialView:
        permissions = row.permissions_json or {}
        if isinstance(permissions, dict):
            perms = permissions.get("permissions") or []
        else:  # pragma: no cover - defensive
            perms = []
        return CredentialView(
            credential_id=row.credential_id,
            user_id=row.user_id,
            exchange=row.exchange,
            environment=row.environment,
            account_label=row.account_label,
            status=row.status,
            validation_status=row.validation_status,
            version=int(row.version),
            key_version=int(row.key_version),
            secret_version=int(row.secret_version),
            permissions=tuple(str(item) for item in perms),
            account_identity=row.account_identity,
            validated_at=row.validated_at,
            last_error_code=row.last_error_code,
            created_at=row.created_at,
            updated_at=row.updated_at,
            revoked_at=row.revoked_at,
        )

    def _context(self, row: ExchangeCredentialV1, secret_type: str) -> ExchangeSecretContext:
        return ExchangeSecretContext(
            user_id=row.user_id,
            exchange=row.exchange,
            environment=row.environment,
            credential_id=row.credential_id,
            secret_type=secret_type,
        )

    def _audit(
        self,
        session: Session,
        event: str,
        *,
        user_id: str,
        success: bool,
        detail: dict[str, Any] | None = None,
    ) -> None:
        session.add(
            AuthAuditEventV1(
                event_type=event[:64],
                user_id=user_id,
                username=None,
                success=bool(success),
                ip_hash=None,
                user_agent_hash=None,
                correlation_id=None,
                detail_json=detail or {},
                created_at=utc_now(),
            )
        )

    @staticmethod
    def _load_owned(
        session: Session, credential_id: str, user_id: str, *, lock: bool = False
    ) -> ExchangeCredentialV1:
        stmt = select(ExchangeCredentialV1).where(
            ExchangeCredentialV1.credential_id == str(credential_id),
            ExchangeCredentialV1.user_id == str(user_id),
        )
        if lock:
            stmt = stmt.with_for_update()
        row = session.execute(stmt).scalar_one_or_none()
        if row is None:
            raise NotFound("credencial não encontrada")
        return row

    # ---------------------------------------------------------------- CRUD
    def create(
        self,
        actor: AuthenticatedUser,
        *,
        exchange: str,
        environment: str,
        account_label: str,
        api_key: str,
        api_secret: str,
        target_user_id: str | None = None,
    ) -> CredentialView:
        owner = str(target_user_id or actor.user_id)
        self._check_owner(actor, owner)
        exchange_norm = _normalize_exchange(exchange)
        if exchange_norm not in self.supported_exchanges:
            raise CredentialValidationError("exchange não suportado")
        env = _normalize_environment(environment)
        label = _normalize_label(account_label)
        key = _validate_secret(api_key, "api_key")
        secret = _validate_secret(api_secret, "api_secret")
        if env == "live" and (not _is_admin(actor) or not self._live_allowed()):
            raise CredentialForbidden(
                "credencial live exige admin e live explicitamente habilitado/aprovado"
            )
        credential_id = str(uuid.uuid4())
        now = utc_now()
        try:
            with self._session_factory() as session:
                with session.begin():
                    apply_user_scope(session, owner)
                    row = ExchangeCredentialV1(
                        credential_id=credential_id,
                        user_id=owner,
                        exchange=exchange_norm,
                        environment=env,
                        account_label=label,
                        status="pending_validation",
                        validation_status="unverified",
                        version=1,
                        key_version=1,
                        secret_version=1,
                        permissions_json={},
                        encrypted_key_reference=f"kms:{credential_id}:api_key:v1",
                        encrypted_secret_reference=f"kms:{credential_id}:api_secret:v1",
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(row)
                    session.flush()
                    key_version = self._vault.put(
                        self._context(row, "api_key"), key, session=session
                    )
                    secret_version = self._vault.put(
                        self._context(row, "api_secret"), secret, session=session
                    )
                    row.key_version = int(key_version)
                    row.secret_version = int(secret_version)
                    self._audit(
                        session,
                        "exchange_credential_created",
                        user_id=owner,
                        success=True,
                        detail={
                            "credential_id": credential_id,
                            "exchange": exchange_norm,
                            "environment": env,
                            "actor": actor.user_id,
                        },
                    )
                    view = self._view(row)
            return view
        except IntegrityError:
            raise Conflict("já existe credencial ativa com este rótulo") from None

    def list_for_user(
        self, actor: AuthenticatedUser, *, target_user_id: str | None = None
    ) -> list[CredentialView]:
        owner = str(target_user_id or actor.user_id)
        self._check_owner(actor, owner)
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                rows = session.execute(
                    select(ExchangeCredentialV1)
                    .where(ExchangeCredentialV1.user_id == owner)
                    .order_by(ExchangeCredentialV1.created_at.desc())
                ).scalars().all()
                return [self._view(row) for row in rows]

    def get(
        self, actor: AuthenticatedUser, credential_id: str, *, target_user_id: str | None = None
    ) -> CredentialView:
        owner = str(target_user_id or actor.user_id)
        self._check_owner(actor, owner)
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                return self._view(self._load_owned(session, credential_id, owner))

    def update_secret(
        self,
        actor: AuthenticatedUser,
        credential_id: str,
        *,
        expected_version: int,
        api_key: str,
        api_secret: str,
    ) -> CredentialView:
        owner = str(actor.user_id)
        key = _validate_secret(api_key, "api_key")
        secret = _validate_secret(api_secret, "api_secret")
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                row = self._load_owned(session, credential_id, owner, lock=True)
                if row.status == "revoked":
                    raise CredentialUnavailable("credencial revogada não pode ser alterada")
                if int(row.version) != int(expected_version):
                    raise Conflict("versão da credencial desatualizada")
                key_version = self._vault.put(self._context(row, "api_key"), key, session=session)
                secret_version = self._vault.put(
                    self._context(row, "api_secret"), secret, session=session
                )
                row.key_version = int(key_version)
                row.secret_version = int(secret_version)
                row.version = int(row.version) + 1
                row.status = "pending_validation"
                row.validation_status = "unverified"
                row.account_identity = None
                row.validated_at = None
                row.last_error_code = None
                row.updated_at = utc_now()
                self._audit(
                    session,
                    "exchange_credential_secret_updated",
                    user_id=owner,
                    success=True,
                    detail={"credential_id": row.credential_id, "version": row.version},
                )
                return self._view(row)

    def update_label(
        self,
        actor: AuthenticatedUser,
        credential_id: str,
        *,
        expected_version: int,
        account_label: str,
    ) -> CredentialView:
        owner = str(actor.user_id)
        label = _normalize_label(account_label)
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                row = self._load_owned(session, credential_id, owner, lock=True)
                if row.status == "revoked":
                    raise CredentialUnavailable("credencial revogada não pode ser alterada")
                if int(row.version) != int(expected_version):
                    raise Conflict("versão da credencial desatualizada")
                row.account_label = label
                row.version = int(row.version) + 1
                row.updated_at = utc_now()
                self._audit(
                    session,
                    "exchange_credential_label_updated",
                    user_id=owner,
                    success=True,
                    detail={"credential_id": row.credential_id, "version": row.version},
                )
                return self._view(row)

    def revoke(self, actor: AuthenticatedUser, credential_id: str) -> CredentialView:
        owner = str(actor.user_id)
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                row = self._load_owned(session, credential_id, owner, lock=True)
                if row.status != "revoked":
                    self._vault.delete(self._context(row, "api_key"), session=session)
                    self._vault.delete(self._context(row, "api_secret"), session=session)
                    row.status = "revoked"
                    row.revoked_at = utc_now()
                    row.version = int(row.version) + 1
                    row.updated_at = utc_now()
                    row.encrypted_key_reference = None
                    row.encrypted_secret_reference = None
                    self._audit(
                        session,
                        "exchange_credential_revoked",
                        user_id=owner,
                        success=True,
                        detail={"credential_id": row.credential_id},
                    )
                return self._view(row)

    def mark_validated(
        self,
        user_id: str,
        credential_id: str,
        *,
        passed: bool,
        account_identity: str | None = None,
        permissions: Iterable[str] = (),
        error_code: str | None = None,
        expected_version: int | None = None,
    ) -> CredentialView:
        """Record a backend validation outcome (never called with secrets)."""
        owner = str(user_id)
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                row = self._load_owned(session, credential_id, owner, lock=True)
                if row.status == "revoked":
                    raise CredentialUnavailable("credencial revogada")
                if expected_version is not None and int(row.version) != int(expected_version):
                    raise Conflict("versão da credencial desatualizada")
                now = utc_now()
                row.validation_status = (
                    "passed" if passed else ("permissions_unverified" if error_code == "permissions_unverified" else "failed")
                )
                row.status = "active" if passed else "invalid"
                row.account_identity = (account_identity or "")[:128] or None
                row.permissions_json = {
                    "permissions": sorted({str(item) for item in permissions}),
                    "validated_by": "backend",
                }
                row.validated_at = now
                row.last_error_code = (error_code or "")[:64] or None
                row.version = int(row.version) + 1
                row.updated_at = now
                self._audit(
                    session,
                    "exchange_credential_validated",
                    user_id=owner,
                    success=passed,
                    detail={
                        "credential_id": row.credential_id,
                        "validation_status": row.validation_status,
                        "error_code": row.last_error_code,
                    },
                )
                return self._view(row)

    # ----------------------------------------------------------- resolution
    def resolve_for_execution(
        self,
        user_id: str,
        credential_id: str,
        *,
        environment: str,
        for_validation: bool = False,
    ) -> ResolvedCredential:
        """Load and decrypt a credential for a backend execution path.

        Refuses revoked/invalid/unvalidated credentials, environment mismatch and
        live use without the global live gate. `for_validation=True` is only
        used by the backend validation route, which must read a
        `pending_validation` pair once to prove it against the exchange.
        """
        owner = str(user_id)
        env = _normalize_environment(environment)
        with self._session_factory() as session:
            with session.begin():
                apply_user_scope(session, owner)
                row = self._load_owned(session, credential_id, owner)
                if row.status == "revoked":
                    raise CredentialUnavailable("credencial revogada")
                if row.status == "invalid" and not for_validation:
                    raise CredentialUnavailable("credencial inválida")
                if not for_validation and (
                    row.status != "active"
                    or row.validation_status not in {"passed", "permissions_unverified"}
                ):
                    raise CredentialUnavailable("credencial ainda não validada")
                if for_validation and row.status not in {"pending_validation", "active", "invalid"}:
                    raise CredentialUnavailable("credencial indisponível para validação")
                if str(row.environment) != env:
                    raise CredentialUnavailable("ambiente da credencial não corresponde")
                if env == "live" and not self._live_allowed():
                    raise CredentialForbidden("live desabilitado")
                api_key = self._vault.resolve(self._context(row, "api_key"), session=session)
                api_secret = self._vault.resolve(self._context(row, "api_secret"), session=session)
                return ResolvedCredential(
                    credential_id=row.credential_id,
                    user_id=row.user_id,
                    exchange=row.exchange,
                    environment=row.environment,
                    credentials=ExchangeCredentials(
                        provider=row.exchange,
                        api_key=api_key,
                        secret_key=api_secret,
                        source="vault",
                    ),
                    version=int(row.version),
                )

    def __repr__(self) -> str:  # pragma: no cover
        return f"ExchangeCredentialService(exchanges={sorted(self.supported_exchanges)})"
