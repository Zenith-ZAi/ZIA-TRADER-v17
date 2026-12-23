"""User secret ciphertext (MFA TOTP) with KMS envelope encryption (B4).

Context: `{user_id, secret_type}`. The plaintext secret is returned only from
`resolve` to the MFA verification code; it is never persisted or logged.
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
from security.scoped_cipher import CiphertextRecord, ScopedEnvelopeVault

_SECRET_TYPES = frozenset({"mfa_totp"})


@dataclass(frozen=True)
class UserSecretContext:
    user_id: str
    secret_type: str

    def __post_init__(self) -> None:
        for name in ("user_id", "secret_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip() or value != value.strip():
                raise ValueError(f"contexto de segredo exige {name}")
        if self.secret_type not in _SECRET_TYPES:
            raise ValueError("secret_type de usuário não suportado")

    def as_dict(self) -> dict[str, str]:
        return {"user_id": self.user_id, "secret_type": self.secret_type}


class SqlUserSecretCiphertextStore:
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
        from database import UserSecretCiphertextV1  # import tardio

        return UserSecretCiphertextV1

    def _run(self, session: Any | None, user_id: str, operation):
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
        context = UserSecretContext(fields.get("user_id", ""), fields.get("secret_type", ""))
        model = self._model()

        def operation(active: Session) -> CiphertextRecord | None:
            row = active.execute(
                select(model).where(
                    model.user_id == context.user_id,
                    model.secret_type == context.secret_type,
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            return CiphertextRecord(ciphertext=bytes(row.ciphertext), version=int(row.version))

        return self._run(session, context.user_id, operation)

    def put(
        self, fields: Mapping[str, str], ciphertext: bytes, *, session: Any | None = None
    ) -> int:
        if not isinstance(ciphertext, (bytes, bytearray)) or not ciphertext:
            raise VaultError("ciphertext vazio não pode ser persistido")
        context = UserSecretContext(fields.get("user_id", ""), fields.get("secret_type", ""))
        model = self._model()
        payload = bytes(ciphertext)

        def operation(active: Session) -> int:
            row = active.execute(
                select(model)
                .where(
                    model.user_id == context.user_id,
                    model.secret_type == context.secret_type,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                active.add(
                    model(
                        user_id=context.user_id,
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
            active.flush()
            return int(row.version)

        for attempt in range(2):
            try:
                return self._run(session, context.user_id, operation)
            except IntegrityError:
                if session is not None or attempt == 1:
                    raise VaultError("conflito ao persistir segredo do usuário") from None
        raise VaultError("falha ao persistir segredo do usuário")  # pragma: no cover

    def delete(self, fields: Mapping[str, str], *, session: Any | None = None) -> None:
        context = UserSecretContext(fields.get("user_id", ""), fields.get("secret_type", ""))
        model = self._model()

        def operation(active: Session) -> None:
            row = active.execute(
                select(model).where(
                    model.user_id == context.user_id,
                    model.secret_type == context.secret_type,
                )
            ).scalar_one_or_none()
            if row is not None:
                active.delete(row)

        self._run(session, context.user_id, operation)


class UserSecretCipher:
    def __init__(self, cipher: ScopedEnvelopeVault) -> None:
        self._cipher = cipher

    def put(self, context: UserSecretContext, secret: str, *, session: Any | None = None) -> int:
        return self._cipher.put(context.as_dict(), secret, session=session)

    def resolve(self, context: UserSecretContext, *, session: Any | None = None) -> str:
        return self._cipher.resolve(context.as_dict(), session=session)

    def delete(self, context: UserSecretContext, *, session: Any | None = None) -> None:
        self._cipher.delete(context.as_dict(), session=session)


class UnavailableUserSecretCipher:
    def __init__(self, reason: str) -> None:
        self._reason = str(reason)

    def _fail(self) -> None:
        raise VaultUnavailable(f"cofre de segredo do usuário indisponível: {self._reason}")

    def put(self, *args: Any, **kwargs: Any) -> int:
        self._fail()

    def resolve(self, *args: Any, **kwargs: Any) -> str:
        self._fail()

    def delete(self, *args: Any, **kwargs: Any) -> None:
        self._fail()


def build_user_secret_cipher(settings: Any, session_factory: Any) -> Any:
    backend = str(getattr(settings, "CREDENTIAL_VAULT_BACKEND", "none") or "none").strip().lower()
    if backend not in {"aws-kms", "aws_kms"}:
        return UnavailableUserSecretCipher(
            "MFA exige CREDENTIAL_VAULT_BACKEND=aws-kms para custodiar o segredo TOTP"
        )
    key_id = str(getattr(settings, "CREDENTIAL_VAULT_KMS_KEY_ID", "") or "")
    try:
        kms = AwsKmsClient(
            key_id, region_name=getattr(settings, "CREDENTIAL_VAULT_KMS_REGION", None)
        )
    except VaultUnavailable as exc:
        return UnavailableUserSecretCipher(str(exc))
    store = SqlUserSecretCiphertextStore(session_factory, key_id=key_id or None)
    cipher = ScopedEnvelopeVault(
        kms,
        store,
        cache_ttl_seconds=float(getattr(settings, "CREDENTIAL_VAULT_CACHE_TTL_SECONDS", 30.0)),
    )
    return UserSecretCipher(cipher)
