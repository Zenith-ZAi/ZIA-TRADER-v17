"""Cofre com envelope encryption sobre KMS (B3, provedor AWS KMS).

Responsabilidades:

- Guardar apenas **ciphertext** (`CiphertextStore`); nunca plaintext em disco.
- Amarrar cada ciphertext à sua credencial via `EncryptionContext`
  (`provider`/`credential`), impedindo troca de blob entre credenciais.
- Cachear o plaintext em memória por TTL curto, invalidando por versão.
- Rotacionar sem reiniciar processo e sem logar valores.

Ainda **não homologado para produção**: falta backend durável de ciphertext
(hoje `InMemoryCiphertextStore`, apenas processo), `boto3` no lockfile e teste
de integração contra o KMS real.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol, runtime_checkable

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

    def _invalidate(self, ref: CredentialRef) -> None:
        with self._lock:
            self._cache.pop(ref, None)

    def put(self, ref: CredentialRef, secret: str) -> int:
        """Cifra e persiste o segredo; retorna a versão gravada."""
        if not isinstance(secret, str) or not secret:
            raise VaultError("segredo deve ser texto não vazio")
        ciphertext = self._kms.encrypt(secret.encode("utf-8"), context=self._context(ref))
        version = self._store.put(ref, ciphertext)
        self._invalidate(ref)
        return version

    def rotate(self, ref: CredentialRef, secret: str) -> int:
        """Rotação exige credencial existente; não cria silenciosamente."""
        if self._store.get(ref) is None:
            raise VaultAccessDenied(f"credencial ausente para rotação: {ref}")
        return self.put(ref, secret)

    def resolve(self, ref: CredentialRef) -> str:
        record = self._store.get(ref)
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
        self._store.delete(ref)
        self._invalidate(ref)

    def status(self) -> dict[str, Any]:
        info = self._kms.describe()
        return {
            "backend": self.backend_name,
            "available": bool(info.get("available", False)),
            "kms_provider": info.get("provider"),
            "entries": self._store.count(),
            "cache_ttl_seconds": self._ttl,
        }

    def __repr__(self) -> str:  # pragma: no cover - garante ausência de segredo
        return f"EnvelopeVault(entries={self._store.count()}, ttl={self._ttl})"
