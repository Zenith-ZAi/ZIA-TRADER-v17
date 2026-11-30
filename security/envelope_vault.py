"""Cofre com envelope encryption sobre KMS (B3, provedor AWS KMS).

Responsabilidades:

- Guardar apenas **ciphertext** (`CiphertextStore`); nunca plaintext em disco.
- Amarrar cada ciphertext à sua credencial via `EncryptionContext`
  (`provider`/`credential`), impedindo troca de blob entre credenciais.
- Cachear o plaintext em memória por TTL curto, invalidando por versão.
- Rotacionar sem reiniciar processo e sem logar valores.

Persistência: `SqlCiphertextStore` grava em `credential_ciphertext_v1`
(migração `d4b8f1c7a2e5`), que não possui coluna de plaintext. O store em memória
(`InMemoryCiphertextStore`) existe apenas para testes e é recusado em
produção/staging por `build_vault`.

Ainda **não homologado para produção**: falta teste de integração contra o AWS
KMS real (exige conta/credencial) e a integração do cofre em `execution/`.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol, runtime_checkable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from security.credential_vault import CredentialRef, VaultAccessDenied, VaultError
from security.kms_client import KmsClient, KmsError


@dataclass(frozen=True, slots=True)
class CiphertextRecord:
    ciphertext: bytes
    version: int


@runtime_checkable
class CiphertextStore(Protocol):
    """Persistência de ciphertext; produção exige backend durável."""

    def get(self, ref: CredentialRef) -> CiphertextRecord | None: ...

    def put(self, ref: CredentialRef, ciphertext: bytes) -> int: ...

    def delete(self, ref: CredentialRef) -> None: ...

    def count(self) -> int: ...


class InMemoryCiphertextStore:
    """Store de processo — suficiente para testes, insuficiente para produção."""

    def __init__(self) -> None:
        self._records: dict[CredentialRef, CiphertextRecord] = {}
        self._lock = threading.Lock()

    def get(self, ref: CredentialRef) -> CiphertextRecord | None:
        with self._lock:
            return self._records.get(ref)

    def put(self, ref: CredentialRef, ciphertext: bytes) -> int:
        if not isinstance(ciphertext, (bytes, bytearray)) or not ciphertext:
            raise VaultError("ciphertext vazio não pode ser persistido")
        with self._lock:
            version = (self._records[ref].version + 1) if ref in self._records else 1
            self._records[ref] = CiphertextRecord(ciphertext=bytes(ciphertext), version=version)
            return version

    def delete(self, ref: CredentialRef) -> None:
        with self._lock:
            self._records.pop(ref, None)

    def count(self) -> int:
        with self._lock:
            return len(self._records)


class SqlCiphertextStore:
    """Store durável de ciphertext (PostgreSQL em produção, SQLite em teste).

    Grava somente o blob do KMS. O `EncryptionContext` não é persistido: ele é
    reconstruído a partir da identidade da credencial, então um blob copiado
    para outra linha deixa de decifrar.
    """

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
        from database import CredentialCiphertextV1  # import tardio: evita ciclo

        return CredentialCiphertextV1

    @staticmethod
    def _identity(ref: CredentialRef) -> tuple[str, str]:
        return (str(ref.provider), str(ref.name))

    def get(self, ref: CredentialRef) -> CiphertextRecord | None:
        model = self._model()
        provider, credential = self._identity(ref)
        with self._session_factory() as session:
            row = session.execute(
                select(model).where(
                    model.provider == provider, model.credential == credential
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            return CiphertextRecord(
                ciphertext=bytes(row.ciphertext), version=int(row.version)
            )

    def put(self, ref: CredentialRef, ciphertext: bytes) -> int:
        if not isinstance(ciphertext, (bytes, bytearray)) or not ciphertext:
            raise VaultError("ciphertext vazio não pode ser persistido")
        model = self._model()
        provider, credential = self._identity(ref)
        payload = bytes(ciphertext)
        for attempt in range(2):
            try:
                with self._session_factory() as session:
                    with session.begin():
                        row = session.execute(
                            select(model)
                            .where(
                                model.provider == provider,
                                model.credential == credential,
                            )
                            .with_for_update()
                        ).scalar_one_or_none()
                        if row is None:
                            session.add(
                                model(
                                    provider=provider,
                                    credential=credential,
                                    version=1,
                                    ciphertext=payload,
                                    kms_key_id=self._key_id,
                                )
                            )
                            session.flush()
                            return 1
                        row.version = int(row.version) + 1
                        row.ciphertext = payload
                        row.kms_key_id = self._key_id
                        session.flush()
                        return int(row.version)
            except IntegrityError:
                # Corrida entre dois `put` iniciais: a segunda tentativa acha a
                # linha e incrementa a versão sob lock.
                if attempt == 1:
                    raise VaultError(
                        "conflito ao persistir ciphertext de credencial"
                    ) from None
                continue
        raise VaultError("falha ao persistir ciphertext de credencial")  # pragma: no cover

    def delete(self, ref: CredentialRef) -> None:
        model = self._model()
        provider, credential = self._identity(ref)
        with self._session_factory() as session:
            with session.begin():
                row = session.execute(
                    select(model).where(
                        model.provider == provider, model.credential == credential
                    )
                ).scalar_one_or_none()
                if row is not None:
                    session.delete(row)

    def count(self) -> int:
        model = self._model()
        with self._session_factory() as session:
            return int(session.execute(select(func.count()).select_from(model)).scalar_one())


def build_sql_ciphertext_store(
    database_url: str, *, key_id: str | None = None, echo: bool = False
) -> SqlCiphertextStore:
    """Cria o store durável a partir de uma URL de banco (sem conectar ainda)."""
    from sqlalchemy import create_engine

    if not str(database_url or "").strip():
        raise VaultError("store durável exige DATABASE_URL")
    engine = create_engine(str(database_url), echo=echo, future=True)
    return SqlCiphertextStore(sessionmaker(bind=engine, expire_on_commit=False), key_id=key_id)


class EnvelopeVault:
    """`CredentialVault` com KMS + cache curto; fail-closed em qualquer erro."""

    backend_name = "aws-kms"

    def __init__(
        self,
        kms: KmsClient,
        store: CiphertextStore | None = None,
        *,
        cache_ttl_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(cache_ttl_seconds, (int, float)) or cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds deve ser numérico e não negativo")
        self._kms = kms
        self._store: CiphertextStore = store or InMemoryCiphertextStore()
        self._ttl = float(cache_ttl_seconds)
        self._clock = clock
        self._cache: dict[CredentialRef, tuple[str, float, int]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _context(ref: CredentialRef) -> dict[str, str]:
        return {"provider": ref.provider, "credential": ref.name}

    def _store_get(self, ref: CredentialRef) -> CiphertextRecord | None:
        try:
            return self._store.get(ref)
        except VaultError:
            raise
        except Exception as exc:  # noqa: BLE001 - store quebrado é fail-closed
            raise VaultError(f"store de ciphertext indisponível ({type(exc).__name__})") from None

    def _store_put(self, ref: CredentialRef, ciphertext: bytes) -> int:
        try:
            return self._store.put(ref, ciphertext)
        except VaultError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VaultError(f"store de ciphertext indisponível ({type(exc).__name__})") from None

    def _store_delete(self, ref: CredentialRef) -> None:
        try:
            self._store.delete(ref)
        except VaultError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VaultError(f"store de ciphertext indisponível ({type(exc).__name__})") from None

    def _invalidate(self, ref: CredentialRef) -> None:
        with self._lock:
            self._cache.pop(ref, None)

    def put(self, ref: CredentialRef, secret: str) -> int:
        """Cifra e persiste o segredo; retorna a versão gravada."""
        if not isinstance(secret, str) or not secret:
            raise VaultError("segredo deve ser texto não vazio")
        ciphertext = self._kms.encrypt(secret.encode("utf-8"), context=self._context(ref))
        version = self._store_put(ref, ciphertext)
        self._invalidate(ref)
        return version

    def rotate(self, ref: CredentialRef, secret: str) -> int:
        """Rotação exige credencial existente; não cria silenciosamente."""
        if self._store_get(ref) is None:
            raise VaultAccessDenied(f"credencial ausente para rotação: {ref}")
        return self.put(ref, secret)

    def resolve(self, ref: CredentialRef) -> str:
        record = self._store_get(ref)
        if record is None:
            raise VaultAccessDenied(f"credencial ausente: {ref}")
        now = self._clock()
        with self._lock:
            cached = self._cache.get(ref)
            if cached is not None and cached[2] == record.version and cached[1] > now:
                return cached[0]
        try:
            plaintext = self._kms.decrypt(record.ciphertext, context=self._context(ref))
        except KmsError as exc:
            # Fail-closed: erro de KMS nunca vira fallback para env.
            raise VaultError(f"cofre indisponível para {ref}: {exc}") from None
        try:
            secret = plaintext.decode("utf-8")
        except UnicodeDecodeError:
            raise VaultError(f"credencial ilegível para {ref}") from None
        with self._lock:
            self._cache[ref] = (secret, now + self._ttl, record.version)
        return secret

    def delete(self, ref: CredentialRef) -> None:
        self._store_delete(ref)
        self._invalidate(ref)

    def status(self) -> dict[str, Any]:
        info = self._kms.describe()
        try:
            entries: int | None = self._store.count()
        except Exception:  # noqa: BLE001 - status nunca derruba o processo
            entries = None
        return {
            "backend": self.backend_name,
            "available": bool(info.get("available", False)) and entries is not None,
            "kms_provider": info.get("provider"),
            "entries": entries,
            "cache_ttl_seconds": self._ttl,
        }

    def __repr__(self) -> str:  # pragma: no cover - garante ausência de segredo
        return f"EnvelopeVault(entries={self._store.count()}, ttl={self._ttl})"
