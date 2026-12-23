"""Argon2id password hashing and password policy (B4).

- Hash apenas: nenhuma função deste módulo devolve ou registra a senha.
- Falha fechada: sem `argon2-cffi`, o hasher levanta `PasswordBackendUnavailable`
  em vez de cair para SHA/plaintext.
- O parâmetro `__repr__` nunca inclui senha ou hash.
"""
from __future__ import annotations

import hmac
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

_MIN_LENGTH = 12
_MAX_LENGTH = 128
_WEAK_PASSWORDS = frozenset(
    {
        "password",
        "password123",
        "123456789012",
        "qwertyuiop12",
        "adminadmin12",
        "changeme1234",
        "senhasenha12",
        "ziaziaziazia",
    }
)


class PasswordError(ValueError):
    """Senha recusada pela política; a mensagem nunca contém a senha."""


class PasswordBackendUnavailable(RuntimeError):
    """Backend Argon2 ausente ou inutilizável (fail-closed)."""


class PasswordMismatch(RuntimeError):
    """A senha não corresponde ao hash armazenado."""


def normalize_password(value: str) -> str:
    """Normaliza Unicode sem alterar o valor semântico da senha."""
    if not isinstance(value, str):
        raise PasswordError("senha deve ser texto")
    return unicodedata.normalize("NFKC", value)


def validate_password_policy(
    password: str,
    *,
    username: str | None = None,
    email: str | None = None,
    min_length: int = _MIN_LENGTH,
) -> str:
    """Valida e devolve a senha normalizada; nunca ecoa o valor na exceção."""
    normalized = normalize_password(password)
    if len(normalized) < int(min_length):
        raise PasswordError(f"senha deve ter pelo menos {int(min_length)} caracteres")
    if len(normalized) > _MAX_LENGTH:
        raise PasswordError(f"senha não pode exceder {_MAX_LENGTH} caracteres")
    if normalized.strip() != normalized or not normalized.strip():
        raise PasswordError("senha não pode começar/terminar com espaço ou ser vazia")
    if normalized.lower() in _WEAK_PASSWORDS:
        raise PasswordError("senha é fraca/conhecida; escolha outra")
    lowered = normalized.lower()
    if username and username.strip().lower() in lowered:
        raise PasswordError("senha não pode conter o nome de usuário")
    if email and email.strip().lower().split("@")[0] and email.strip().lower().split("@")[0] in lowered:
        raise PasswordError("senha não pode conter o identificador do e-mail")
    if re.fullmatch(r"(.)\1+", normalized):
        raise PasswordError("senha não pode ser um único caractere repetido")
    classes = sum(
        bool(regex.search(normalized))
        for regex in (re.compile(r"[a-z]"), re.compile(r"[A-Z]"), re.compile(r"\d"), re.compile(r"[^A-Za-z0-9]"))
    )
    if classes < 2:
        raise PasswordError("senha deve combinar pelo menos duas classes de caracteres")
    return normalized


@dataclass
class Argon2idHasher:
    """Wrapper fino de `argon2.PasswordHasher` com parâmetros explícitos."""

    memory_cost: int = 65536
    time_cost: int = 3
    parallelism: int = 4
    hash_len: int = 32
    salt_len: int = 16

    def __post_init__(self) -> None:
        self._hasher: Any | None = None

    def _backend(self) -> Any:
        if self._hasher is not None:
            return self._hasher
        try:
            from argon2 import PasswordHasher  # type: ignore[import-not-found]
            from argon2.exceptions import (  # type: ignore[import-not-found]
                InvalidHashError,
                VerificationError,
                VerifyMismatchError,
            )
        except ModuleNotFoundError:
            raise PasswordBackendUnavailable(
                "argon2-cffi não instalado; hashing de senha indisponível (fail-closed)"
            ) from None
        self._argon2_errors = (InvalidHashError, VerificationError, VerifyMismatchError)
        self._hasher = PasswordHasher(
            time_cost=int(self.time_cost),
            memory_cost=int(self.memory_cost),
            parallelism=int(self.parallelism),
            hash_len=int(self.hash_len),
            salt_len=int(self.salt_len),
        )
        return self._hasher

    def hash(self, password: str) -> str:
        normalized = normalize_password(password)
        if not normalized:
            raise PasswordError("senha vazia")
        return str(self._backend().hash(normalized))

    def verify(self, password_hash: str, password: str) -> bool:
        """Compara em tempo constante via Argon2; erros de formato são recusa."""
        try:
            self._backend().verify(str(password_hash), normalize_password(password))
            return True
        except self._argon2_errors:  # type: ignore[attr-defined]
            return False
        except PasswordBackendUnavailable:
            raise
        except Exception:  # noqa: BLE001 - hash corrompido é recusa, nunca exceção crua
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        try:
            return bool(self._backend().check_needs_rehash(str(password_hash)))
        except Exception:  # noqa: BLE001
            return True

    def verify_or_update(self, password_hash: str, password: str) -> tuple[bool, str | None]:
        if not self.verify(password_hash, password):
            return False, None
        return True, self.hash(password) if self.needs_rehash(password_hash) else None

    def dummy_verify(self, password: str) -> None:
        """Consome tempo equivalente para usuário inexistente (anti-enumeração)."""
        dummy = getattr(self, "_dummy_hash", None)
        if dummy is None:
            dummy = self.hash("timing-equalization-dummy-password-2026")
            self._dummy_hash = dummy
        self.verify(dummy, password)

    def __repr__(self) -> str:  # pragma: no cover - nunca expõe hash/senha
        return (
            f"Argon2idHasher(memory_cost={self.memory_cost}, time_cost={self.time_cost}, "
            f"parallelism={self.parallelism})"
        )


def build_password_hasher(settings: Any) -> Argon2idHasher:
    return Argon2idHasher(
        memory_cost=int(getattr(settings, "AUTH_ARGON2_MEMORY_KIB", 65536)),
        time_cost=int(getattr(settings, "AUTH_ARGON2_TIME_COST", 3)),
        parallelism=int(getattr(settings, "AUTH_ARGON2_PARALLELISM", 4)),
    )


def constant_time_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(str(left).encode("utf-8"), str(right).encode("utf-8"))
