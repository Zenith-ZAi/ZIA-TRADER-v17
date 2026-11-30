"""EnvelopeVault + KmsClient (B3, AWS KMS): amarração de contexto, cache e rotação."""
from __future__ import annotations

import pytest

from config.settings import Settings
from security.credential_vault import (
    CredentialRef,
    UnavailableVault,
    VaultAccessDenied,
    VaultError,
    build_vault,
)
from security.envelope_vault import EnvelopeVault, InMemoryCiphertextStore
from security.kms_client import AwsKmsClient, FakeKms, KmsError

_REF = CredentialRef(provider="binance", name="api_secret")
_OTHER = CredentialRef(provider="binance", name="api_key")


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _vault(ttl: float = 30.0):
    kms = FakeKms()
    clock = _Clock()
    return EnvelopeVault(kms, cache_ttl_seconds=ttl, clock=clock), kms, clock


def test_kms_roundtrip_and_context_binding():
    kms = FakeKms()
    blob = kms.encrypt(b"top-secret", context={"provider": "binance", "credential": "api_secret"})
    assert b"top-secret" not in blob
    assert kms.decrypt(blob, context={"provider": "binance", "credential": "api_secret"}) == b"top-secret"
    with pytest.raises(KmsError, match="contexto"):
        kms.decrypt(blob, context={"provider": "binance", "credential": "api_key"})
    with pytest.raises(KmsError):
        kms.encrypt(b"x", context={})


def test_vault_stores_only_ciphertext_and_resolves_secret():
    vault, kms, _ = _vault()
    version = vault.put(_REF, "s3cr3t-value")
    assert version == 1

    store = InMemoryCiphertextStore()
    vault_with_store = EnvelopeVault(FakeKms(), store)
    vault_with_store.put(_REF, "s3cr3t-value")
    record = store.get(_REF)
    assert record is not None and record.version == 1
    assert b"s3cr3t-value" not in record.ciphertext

    assert vault.resolve(_REF) == "s3cr3t-value"
    assert "s3cr3t-value" not in repr(vault)
    assert "s3cr3t-value" not in str(vault.status())


def test_cache_avoids_repeated_decrypt_until_ttl_expires():
    vault, kms, clock = _vault(ttl=30.0)
    vault.put(_REF, "value-1")
    assert vault.resolve(_REF) == "value-1"
    assert kms.calls.count("decrypt") == 1
    assert vault.resolve(_REF) == "value-1"
    assert kms.calls.count("decrypt") == 1

    clock.advance(31)
    assert vault.resolve(_REF) == "value-1"
    assert kms.calls.count("decrypt") == 2


def test_rotation_invalidates_cache_and_bumps_version():
    vault, kms, _ = _vault()
    assert vault.put(_REF, "old-secret") == 1
    assert vault.resolve(_REF) == "old-secret"
    decrypts_before = kms.calls.count("decrypt")

    assert vault.rotate(_REF, "new-secret") == 2
    assert vault.resolve(_REF) == "new-secret"
    assert kms.calls.count("decrypt") == decrypts_before + 1


def test_rotate_requires_existing_credential():
    vault, _, _ = _vault()
    with pytest.raises(VaultAccessDenied):
        vault.rotate(_REF, "x")


def test_missing_credential_and_swapped_ciphertext_fail_closed():
    vault, _, _ = _vault()
    with pytest.raises(VaultAccessDenied):
        vault.resolve(_OTHER)

    store = InMemoryCiphertextStore()
    vault = EnvelopeVault(FakeKms(), store)
    vault.put(_REF, "secret-a")
    # Troca o blob para outra credencial: o contexto não confere e falha.
    store.put(_OTHER, store.get(_REF).ciphertext)
    with pytest.raises(VaultError, match="cofre indisponível"):
        vault.resolve(_OTHER)


def test_build_vault_aws_kms_is_fail_closed_without_key_or_credentials(monkeypatch, tmp_path):
    """Sem chave, sem região ou sem credencial AWS, o cofre nunca cai para env."""
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'vault.db'}")
    monkeypatch.setenv("CREDENTIAL_VAULT_BACKEND", "aws-kms")
    settings = Settings(_env_file=None)
    assert isinstance(build_vault(settings), UnavailableVault)

    monkeypatch.setenv("CREDENTIAL_VAULT_KMS_KEY_ID", "arn:aws:kms:sa-east-1:1:key/abc")
    settings = Settings(_env_file=None)
    vault = build_vault(settings)
    # `boto3` está no lockfile, mas este ambiente não tem região/credencial AWS:
    # a construção falha fechada (UnavailableVault) ou o cliente existe e a
    # resolução falha em VaultError. Nunca há fallback silencioso.
    with pytest.raises(VaultError):
        vault.resolve(_REF)


def test_build_vault_aws_kms_with_region_never_leaks_secret(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'vault3.db'}")
    monkeypatch.setenv("CREDENTIAL_VAULT_BACKEND", "aws-kms")
    monkeypatch.setenv("CREDENTIAL_VAULT_KMS_KEY_ID", "arn:aws:kms:sa-east-1:1:key/abc")
    monkeypatch.setenv("CREDENTIAL_VAULT_KMS_REGION", "sa-east-1")
    vault = build_vault(Settings(_env_file=None))
    if not isinstance(vault, UnavailableVault):
        with pytest.raises(VaultError) as excinfo:
            vault.resolve(_REF)
        assert "secret" not in str(excinfo.value).lower()


def test_generic_kms_backend_points_to_aws_kms(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'vault2.db'}")
    monkeypatch.setenv("CREDENTIAL_VAULT_BACKEND", "kms")
    vault = build_vault(Settings(_env_file=None))
    assert isinstance(vault, UnavailableVault)
    assert "aws-kms" in vault.status()["reason"]


class _StubBotoKms:
    def __init__(self) -> None:
        self.encrypt_kwargs: dict | None = None
        self.decrypt_kwargs: dict | None = None

    def encrypt(self, **kwargs):
        self.encrypt_kwargs = kwargs
        return {"CiphertextBlob": b"blob-from-aws"}

    def decrypt(self, **kwargs):
        self.decrypt_kwargs = kwargs
        return {"Plaintext": b"plaintext-from-aws"}


def test_aws_client_passes_encryption_context_and_maps_errors():
    stub = _StubBotoKms()
    client = AwsKmsClient("key-1", client=stub)
    context = {"provider": "binance", "credential": "api_secret"}
    assert client.encrypt(b"plain", context=context) == b"blob-from-aws"
    assert stub.encrypt_kwargs["EncryptionContext"] == context
    assert stub.encrypt_kwargs["KeyId"] == "key-1"

    assert client.decrypt(b"blob", context=context) == b"plaintext-from-aws"
    assert stub.decrypt_kwargs["EncryptionContext"] == context

    class _Failing:
        def decrypt(self, **kwargs):
            raise RuntimeError("AccessDenied for user with plaintext=secret")

    with pytest.raises(KmsError) as excinfo:
        AwsKmsClient("key-1", client=_Failing()).decrypt(b"blob", context=context)
    assert "secret" not in str(excinfo.value)
    assert "AccessDenied" not in str(excinfo.value)


def test_aws_client_requires_key_id():
    with pytest.raises(VaultError, match="KMS_KEY_ID"):
        AwsKmsClient("  ")
