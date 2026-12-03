"""Cliente KMS — contrato, fake determinístico e wrapper AWS KMS (B3).

Provedor escolhido: **AWS KMS**. Este módulo não guarda segredos: apenas
cifra/decifra bytes com contexto de criptografia (`EncryptionContext`), que é o
mecanismo do KMS para amarrar um ciphertext à sua credencial (AAD).

`boto3` é dependência declarada em `requirements.txt` e travada em
`requirements.lock` (boto3/botocore/s3transfer/jmespath, hash-pinned). O import
continua tardio para que ambientes sem o pacote sigam falhando fechado com
`VaultUnavailable`, nunca caindo para env.
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, runtime_checkable

from security.credential_vault import VaultUnavailable


class KmsError(RuntimeError):
    """Falha de KMS; mensagens nunca incluem plaintext nem ciphertext."""


def _canonical_context(context: Mapping[str, str]) -> bytes:
    """Serialização estável do contexto para uso como AAD."""
    if not isinstance(context, Mapping) or not context:
        raise KmsError("contexto de criptografia é obrigatório")
    items = sorted((str(key), str(value)) for key, value in context.items())
    return b"\x1f".join(f"{key}={value}".encode("utf-8") for key, value in items)


@runtime_checkable
class KmsClient(Protocol):
    """Contrato mínimo de um provedor KMS."""

    def encrypt(self, plaintext: bytes, *, context: Mapping[str, str]) -> bytes: ...

    def decrypt(self, ciphertext: bytes, *, context: Mapping[str, str]) -> bytes: ...

    def describe(self) -> dict[str, Any]: ...


@dataclass
class FakeKms:
    """KMS determinístico para testes — **não** é criptografia de produção.

    Usa HMAC-SHA256 como keystream e um tag que amarra o ciphertext ao contexto,
    reproduzindo a propriedade relevante do KMS real: decifrar com contexto
    diferente falha.
    """

    master_key: bytes = b"fake-kms-master-key-for-tests-only"
    key_id: str = "fake-key"
    calls: list[str] = field(default_factory=list)

    def _keystream(self, size: int, context_bytes: bytes, nonce: bytes) -> bytes:
        blocks, output = [], b""
        counter = 0
        while len(output) < size:
            blocks.append(
                hmac.new(
                    self.master_key,
                    context_bytes + nonce + counter.to_bytes(4, "big"),
                    hashlib.sha256,
                ).digest()
            )
            output = b"".join(blocks)
            counter += 1
        return output[:size]

    def encrypt(self, plaintext: bytes, *, context: Mapping[str, str]) -> bytes:
        if not isinstance(plaintext, (bytes, bytearray)) or not plaintext:
            raise KmsError("plaintext vazio")
        context_bytes = _canonical_context(context)
        nonce = hashlib.sha256(plaintext + context_bytes + self.key_id.encode()).digest()[:16]
        keystream = self._keystream(len(plaintext), context_bytes, nonce)
        body = bytes(a ^ b for a, b in zip(plaintext, keystream))
        tag = hmac.new(self.master_key, context_bytes + nonce + body, hashlib.sha256).digest()[:16]
        self.calls.append("encrypt")
        return b"FAKEKMS1" + nonce + tag + body

    def decrypt(self, ciphertext: bytes, *, context: Mapping[str, str]) -> bytes:
        if not isinstance(ciphertext, (bytes, bytearray)) or not bytes(ciphertext).startswith(b"FAKEKMS1"):
            raise KmsError("ciphertext inválido")
        context_bytes = _canonical_context(context)
        raw = bytes(ciphertext)[len(b"FAKEKMS1"):]
        nonce, tag, body = raw[:16], raw[16:32], raw[32:]
        expected = hmac.new(self.master_key, context_bytes + nonce + body, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            raise KmsError("contexto de criptografia não corresponde ao ciphertext")
        keystream = self._keystream(len(body), context_bytes, nonce)
        self.calls.append("decrypt")
        return bytes(a ^ b for a, b in zip(body, keystream))

    def describe(self) -> dict[str, Any]:
        return {"provider": "fake", "key_id": self.key_id, "available": True}


class AwsKmsClient:
    """Wrapper fino sobre `boto3.client("kms")`; import tardio e fail-closed."""

    provider = "aws-kms"

    @staticmethod
    def region_from_key_arn(key_id: str) -> str | None:
        """Extrai a região de um ARN de CMK: `arn:aws:kms:<região>:<conta>:key/<id>`.

        O ARN é a fonte de verdade: usar uma região diferente do ARN sempre falha
        com `NotFoundException`, mesmo com credencial e política corretas.
        """
        parts = str(key_id or "").strip().split(":")
        if len(parts) >= 6 and parts[0] == "arn" and parts[2] == "kms" and parts[3]:
            return parts[3]
        return None

    def __init__(self, key_id: str, *, region_name: str | None = None, client: Any | None = None) -> None:
        if not str(key_id or "").strip():
            raise VaultUnavailable("CREDENTIAL_VAULT_KMS_KEY_ID é obrigatório para AWS KMS")
        self.key_id = str(key_id)
        self.region_name = self.region_from_key_arn(self.key_id) or (str(region_name).strip() if region_name else None)
        if client is not None:
            self._client = client
            return
        try:  # import tardio: mantém o cofre indisponível sem o pacote
            import boto3  # type: ignore[import-not-found]
        except ModuleNotFoundError:
            raise VaultUnavailable(
                "boto3 não instalado; AWS KMS indisponível (instale a partir de "
                "requirements.lock antes de habilitar o cofre)"
            ) from None
        try:
            self._client = boto3.client("kms", region_name=self.region_name)
        except Exception as exc:  # noqa: BLE001 - credencial/região ausente é fail-closed
            raise VaultUnavailable(
                "AWS KMS indisponível: cliente não pôde ser criado "
                f"({type(exc).__name__}); verifique região e credencial da instância"
            ) from None

    def encrypt(self, plaintext: bytes, *, context: Mapping[str, str]) -> bytes:
        _canonical_context(context)  # valida antes de chamar a rede
        try:
            response = self._client.encrypt(
                KeyId=self.key_id,
                Plaintext=plaintext,
                EncryptionContext=dict(context),
            )
        except Exception as exc:  # noqa: BLE001 - normaliza sem vazar conteúdo
            raise KmsError(f"falha ao cifrar credencial no AWS KMS: {type(exc).__name__}") from None
        blob = response.get("CiphertextBlob")
        if not isinstance(blob, (bytes, bytearray)) or not blob:
            raise KmsError("AWS KMS retornou ciphertext vazio")
        return bytes(blob)

    def decrypt(self, ciphertext: bytes, *, context: Mapping[str, str]) -> bytes:
        _canonical_context(context)
        try:
            response = self._client.decrypt(
                CiphertextBlob=ciphertext,
                EncryptionContext=dict(context),
            )
        except Exception as exc:  # noqa: BLE001 - contexto errado e IAM caem aqui
            raise KmsError(f"falha ao decifrar credencial no AWS KMS: {type(exc).__name__}") from None
        plaintext = response.get("Plaintext")
        if not isinstance(plaintext, (bytes, bytearray)) or not plaintext:
            raise KmsError("AWS KMS retornou plaintext vazio")
        return bytes(plaintext)

    def describe(self) -> dict[str, Any]:
        return {"provider": self.provider, "key_id": self.key_id, "available": True}
