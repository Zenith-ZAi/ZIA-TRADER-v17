"""Auditoria B3 contra AWS KMS real.

Executa as verificacoes exigidas para declarar o cofre homologado, sem imprimir
plaintext nem credencial:

1. `DescribeKey`: chave existe, esta `Enabled` e e gerenciada pelo cliente.
2. Roundtrip `encrypt`/`decrypt` com `EncryptionContext`.
3. `decrypt` com contexto diferente **precisa falhar** (prova de AAD).
4. `EnvelopeVault` + store duravel: `put`, `resolve`, `rotate` e versao.
5. Ausencia de plaintext no arquivo do banco de ciphertext.

Variaveis exigidas:
    ZIA_AWS_KMS_KEY_ID   ARN ou alias da chave
    ZIA_AWS_KMS_REGION   regiao (default: AWS_REGION)
Credenciais: cadeia padrao do boto3 (env, perfil, role da instancia).

Saida: JSON com evidencias (sem segredo). Codigos: 0 aprovado, 1 falha,
2 configuracao ausente.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from database import CredentialCiphertextV1  # noqa: E402
from security.credential_vault import CredentialRef, VaultError  # noqa: E402
from security.envelope_vault import EnvelopeVault, SqlCiphertextStore  # noqa: E402
from security.kms_client import AwsKmsClient, KmsError  # noqa: E402

CONTEXT = {"provider": "binance", "credential": "api_key"}
WRONG_CONTEXT = {"provider": "binance", "credential": "api_secret"}


def _region_from_arn(key_id: str) -> str | None:
    """ARN de CMK carrega a regiao: `arn:aws:kms:<region>:<account>:key/<id>`.

    Usar a regiao errada devolve `NotFoundException`, que parece "chave nao
    existe" quando na verdade e configuracao (visto na homologacao real).
    """
    parts = key_id.split(":")
    if len(parts) >= 6 and parts[0] == "arn" and parts[2] == "kms":
        return parts[3] or None
    return None


def _fail(reason: str) -> int:
    print(json.dumps({"status": "FAILED", "reason": reason}, ensure_ascii=False))
    return 1


def main() -> int:
    key_id = (os.getenv("ZIA_AWS_KMS_KEY_ID") or "").strip()
    arn_region = _region_from_arn(key_id)
    explicit_region = (os.getenv("ZIA_AWS_KMS_REGION") or "").strip()
    region = (explicit_region or arn_region or os.getenv("AWS_REGION") or "").strip()
    region_source = "env" if explicit_region else ("arn" if arn_region else "AWS_REGION")
    if not key_id:
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "reason": "ZIA_AWS_KMS_KEY_ID ausente; nenhuma chamada ao KMS foi feita",
                },
                ensure_ascii=False,
            )
        )
        return 2

    try:
        import boto3
    except ModuleNotFoundError:
        return _fail("boto3 nao instalado (use requirements.lock)")

    try:
        session = boto3.session.Session(region_name=region or None)
        if session.get_credentials() is None:
            print(
                json.dumps(
                    {
                        "status": "BLOCKED",
                        "reason": "credencial AWS ausente na cadeia padrao do boto3",
                    },
                    ensure_ascii=False,
                )
            )
            return 2
        raw = session.client("kms")
        described = raw.describe_key(KeyId=key_id)["KeyMetadata"]
    except Exception as exc:  # noqa: BLE001
        code = getattr(exc, "response", {}).get("Error", {}).get("Code") if hasattr(exc, "response") else None
        detail = f"{type(exc).__name__}{f' ({code})' if code else ''}"
        return _fail(f"DescribeKey falhou: {detail} na regiao {region or 'default'}")

    evidence: dict[str, object] = {
        "status": "PASSED",
        "region": {"used": region or "default", "source": region_source},
        "key": {
            "arn_suffix": str(described.get("Arn", ""))[-12:],
            "state": described.get("KeyState"),
            "manager": described.get("KeyManager"),
            "origin": described.get("Origin"),
        },
        "checks": {},
    }
    if described.get("KeyState") != "Enabled":
        return _fail(f"chave nao esta Enabled: {described.get('KeyState')}")

    kms = AwsKmsClient(key_id, region_name=region or None, client=raw)
    secret = "auditoria-b3-valor-sintetico-123456"

    blob = kms.encrypt(secret.encode(), context=CONTEXT)
    evidence["checks"]["encrypt"] = {"ciphertext_bytes": len(blob)}
    plain = kms.decrypt(blob, context=CONTEXT).decode()
    if plain != secret:
        return _fail("roundtrip encrypt/decrypt divergiu")
    evidence["checks"]["roundtrip"] = "ok"

    try:
        kms.decrypt(blob, context=WRONG_CONTEXT)
    except KmsError:
        evidence["checks"]["wrong_context_rejected"] = True
    else:
        return _fail("decrypt com contexto errado foi aceito (AAD nao aplicado)")

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "kms-audit.db"
        engine = create_engine(f"sqlite:///{db_path}", future=True)
        CredentialCiphertextV1.__table__.create(engine)
        store = SqlCiphertextStore(sessionmaker(bind=engine, expire_on_commit=False), key_id=key_id)
        vault = EnvelopeVault(kms, store, cache_ttl_seconds=0.0)
        ref = CredentialRef(provider="binance", name="api_key")
        first = vault.put(ref, secret)
        if vault.resolve(ref) != secret:
            return _fail("resolve apos put divergiu")
        second = vault.rotate(ref, secret + "-rotacionado")
        if second != first + 1:
            return _fail("rotacao nao incrementou a versao")
        if vault.resolve(ref) != secret + "-rotacionado":
            return _fail("resolve apos rotacao divergiu")
        engine.dispose()
        raw_db = db_path.read_bytes()
        if secret.encode() in raw_db:
            return _fail("plaintext encontrado no banco de ciphertext")
        evidence["checks"]["durable_store"] = {
            "versions": [first, second],
            "plaintext_in_db": False,
        }

    evidence["checks"]["vault_status"] = vault.status()
    print(json.dumps(evidence, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except VaultError as exc:
        sys.exit(_fail(f"VaultError: {exc}"))
