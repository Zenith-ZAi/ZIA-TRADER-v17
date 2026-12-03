# B3 — fechamento da homologação do cofre AWS KMS

- **Data:** 2026-12-03
- **Conta:** `034926093592` · usuário `Manus-ZiaV17`
- **CMK:** `arn:aws:kms:us-east-2:034926093592:key/68854ab3-c296-47b3-857a-4d0e11148227`
- **Região:** `us-east-2` (derivada do ARN, não do ambiente)
- **Veredito:** **B3 FECHADO** — auditoria `PASSED` (exit 0) e testes de integração real passando.

## 1. Prova de que as políticas foram aplicadas

`DescribeKey` era o comando que falhava com `AccessDeniedException`. Agora responde:

```
KeyId: 68854ab3-c296-47b3-857a-4d0e11148227
KeyState: Enabled · KeyManager: CUSTOMER · KeyUsage: ENCRYPT_DECRYPT
Origin: AWS_KMS · CreationDate: 2026-11-30T17:19:35Z
```

O comando foi executado via `boto3` (equivalente ao `aws kms describe-key` informado), porque a AWS CLI não está instalada no Sandbox — o efeito é idêntico, mesma API e mesmas credenciais.

## 2. Auditoria completa (`scripts/homologation/aws_kms_audit.py`)

```json
{
  "status": "PASSED",
  "region": {"used": "us-east-2", "source": "arn"},
  "key": {"arn_suffix": "4d0e11148227", "state": "Enabled", "manager": "CUSTOMER", "origin": "AWS_KMS"},
  "checks": {
    "encrypt": {"ciphertext_bytes": 187},
    "roundtrip": "ok",
    "wrong_context_rejected": true,
    "durable_store": {"versions": [1, 2], "plaintext_in_db": false},
    "vault_status": {"backend": "aws-kms", "kms_provider": "aws-kms"}
  }
}
EXIT=0
```

As cinco verificações que definem o aceite:

| Verificação | Resultado | Significado |
|---|---|---|
| `encrypt` | 187 bytes de ciphertext | a CMK cifra de verdade, não é mock |
| `roundtrip` | `ok` | decifra e devolve o plaintext original |
| `wrong_context_rejected` | `true` | encryption context vincula a credencial ao seu dono; contexto trocado falha |
| `durable_store` | versões 1 e 2, **sem plaintext no banco** | store durável versionado e sem vazamento |
| região | `us-east-2` **derivada do ARN** | elimina a classe de erro que travou a rodada anterior |

## 3. Testes de integração real (antes `SKIPPED`, agora `PASSED`)

```
tests/test_aws_kms_integration.py ..   2 passed
```

- `test_real_kms_context_binding`: cifra, decifra e **rejeita** decifragem com contexto diferente.
- `test_real_kms_envelope_vault_with_durable_store`: `EnvelopeVault` + `SqlCiphertextStore` com KMS real, versão 1 gravada e recuperada.

## 4. Defeito real encontrado e corrigido nesta rodada

Os dois testes falhavam com `KmsError: falha ao cifrar credencial no AWS KMS: NotFoundException`, mesmo com política correta. Causa: o ambiente define `AWS_REGION=us-east-1`, mas a CMK vive em `us-east-2`. O harness de auditoria já derivava a região do ARN; **o cliente de produção não**.

Correção em `security/kms_client.py`:

```python
@staticmethod
def region_from_key_arn(key_id: str) -> str | None:
    """arn:aws:kms:<região>:<conta>:key/<id> — o ARN é a fonte de verdade."""
```

`AwsKmsClient` passa a usar `region_from_key_arn(key_id) or region_name`, isto é, **o ARN vence a região do ambiente**. Sem isso, um deploy com `AWS_REGION` divergente falharia em produção com um erro que parece permissão, mas é região — um diagnóstico caro e silencioso.

Cobertura de regressão: `tests/test_kms_region_resolution.py` (5 testes), incluindo precedência do ARN sobre região passada e rejeição de `key_id` vazio.

## 5. O que isso fecha e o que continua aberto

**Fechado:** B3 — cliente KMS, envelope vault, store durável cifrado, binding por contexto, auditoria real e testes de integração. A credencial de exchange agora **pode** ser resolvida pelo cofre (`CREDENTIAL_VAULT_BACKEND=aws-kms`), e a política `fail-closed` de `security/exchange_credentials.py` deixa de ser apenas teórica em produção.

**Continua aberto (não é B3):**
- **Migração da credencial de exchange para o cofre**: hoje ela ainda é resolvida por ambiente (permitido fora de produção). Migrar exige gravar `binance/api_key` e `binance/api_secret` via `EnvelopeVault.put` e virar `EXCHANGE_CREDENTIAL_SOURCE=vault`.
- **CloudTrail e rotação**: a auditoria não cobre trilha de auditoria da AWS nem rotação automática de CMK; estão listados como pendência de operação em `ENGINEERING_BLOCKERS.md`.
- **Chaves de produção**: as chaves atuais são de Spot Testnet; o cofre está pronto, mas não há chave real de produção para custodiar.
