"""Envelope encryption with a full, caller-defined KMS context (B4).

B3's `EnvelopeVault` binds `{provider, credential}`. B4 needs a richer context
(`user_id`, `exchange`, `environment`, `credential_id`, `secret_type`), so this
module provides a small generic vault that reuses the same `KmsClient` contract
and a pluggable ciphertext store. The context is rebuilt from the key on every
decrypt, which makes a copied blob undecryptable under another identity.

No plaintext is logged, cached beyond the short TTL, or returned by `status`.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from security.credential_vault import VaultAccessDenied, VaultError
from security.kms_client import KmsClient, KmsError

_ContextKey = tuple[tuple[str, str], ...]


def context_from(fields: Mapping[str, str]) -> dict[str, str]:
    """Validate and normalize an encryption context (all values non-empty)."""
    if not isinstance(fields, Mapping) or not fields:
        raise VaultError("contexto de criptografia é obrigatório")
    normalized: dict[str, str] = {}
    for key, value in fields.items():
        name = str(key).strip()
        text = str(value).strip()
        if not name or not text:
            raise VaultError("contexto de criptografia não pode ter campo vazio")
        if name != key:
            raise VaultError("nome de campo do contexto não pode ter espaços nas bordas")
        normalized[name] = text
    return normalized


@dataclass(frozen=True)
class CiphertextRecord:
    ciphertext: bytes
    version: int


@runtime_checkable
class ScopedCiphertextStore(Protocol):
    def get(self, fields: Mapping[str, str], *, session: Any | None = None) -> CiphertextRecord | None: ...

    def put(self, fields: Mapping[str, str], ciphertext: bytes, *, session: Any | None = None) -> int: ...

    def delete(self, fields: Mapping[str, str], *, session: Any | None = None) -> None: ...


class ScopedEnvelopeVault:
    """KMS envelope vault with a deterministic, full encryption context."""

    def __init__(
        self,
        kms: KmsClient,
        store: ScopedCiphertextStore,
        *,
        cache_ttl_seconds: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not isinstance(cache_ttl_seconds, (int, float)) or cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds deve ser numérico e não negativo")
        self._kms = kms
        self._store = store
        self._ttl = float(cache_ttl_seconds)
        self._clock = clock
        self._cache: dict[_ContextKey, tuple[str, float, int]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(fields: Mapping[str, str]) -> _ContextKey:
        context = context_from(fields)
        return tuple(sorted(context.items()))

    @staticmethod
    def _context(key: _ContextKey) -> dict[str, str]:
        return dict(key)

    def _store_get(self, key: _ContextKey, session: Any | None) -> CiphertextRecord | None:
        try:
            return self._store.get(dict(key), session=session)
        except VaultError:
            raise
        except Exception as exc:  # noqa: BLE001 - store quebrado é fail-closed
            raise VaultError(f"store de ciphertext indisponível ({type(exc).__name__})") from None

    def _invalidate(self, key: _ContextKey) -> None:
        with self._lock:
            self._cache.pop(key, None)

    def put(
        self, fields: Mapping[str, str], secret: str, *, session: Any | None = None
    ) -> int:
        """Encrypt and persist; returns the new ciphertext version."""
        if not isinstance(secret, str) or not secret:
            raise VaultError("segredo deve ser texto não vazio")
        key = self._key(fields)
        ciphertext = self._kms.encrypt(secret.encode("utf-8"), context=self._context(key))
        try:
            version = self._store.put(dict(key), ciphertext, session=session)
        except VaultError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VaultError(f"store de ciphertext indisponível ({type(exc).__name__})") from None
        self._invalidate(key)
        return version

    def resolve(
        self, fields: Mapping[str, str], *, session: Any | None = None
    ) -> str:
        key = self._key(fields)
        record = self._store_get(key, session)
        if record is None:
            raise VaultAccessDenied("credencial ausente no cofre")
        now = self._clock()
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None and cached[2] == record.version and cached[1] > now:
                return cached[0]
        try:
            plaintext = self._kms.decrypt(record.ciphertext, context=self._context(key))
        except KmsError as exc:
            # Fail-closed: erro de KMS nunca vira fallback para env.
            raise VaultError(f"cofre indisponível: {exc}") from None
        try:
            secret = plaintext.decode("utf-8")
        except UnicodeDecodeError:
            raise VaultError("credencial ilegível no cofre") from None
        with self._lock:
            self._cache[key] = (secret, now + self._ttl, record.version)
        return secret

    def delete(self, fields: Mapping[str, str], *, session: Any | None = None) -> None:
        key = self._key(fields)
        try:
            self._store.delete(dict(key), session=session)
        except VaultError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise VaultError(f"store de ciphertext indisponível ({type(exc).__name__})") from None
        self._invalidate(key)

    def __repr__(self) -> str:  # pragma: no cover - nunca expõe contexto/segredo
        return f"ScopedEnvelopeVault(entries={len(self._cache)}, ttl={self._ttl})"
