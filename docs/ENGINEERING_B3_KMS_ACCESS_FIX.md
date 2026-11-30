# B3 — Credencial AWS recebida: diagnóstico de permissão e correção exata

Data: 2026-11-30T19:23Z · Conta: `034926093592` · Usuário IAM:
`Manus-ZiaV17` · CMK: `arn:aws:kms:us-east-2:034926093592:key/68854ab3-…-4d0e11148227`

## O que a credencial permite hoje

| Verificação | Resultado | Leitura |
| --- | --- | --- |
| `sts:GetCallerIdentity` | **ok** | credencial válida; identidade `user/Manus-ZiaV17` |
| `kms:DescribeKey` (us-east-2) | **AccessDeniedException** | sem permissão de leitura de metadados |
| `kms:Encrypt` | **AccessDeniedException** | sem permissão de criptografia |
| `kms:GenerateDataKey` | **AccessDeniedException** | sem permissão de DEK |
| `kms:ListKeys` / `kms:ListAliases` | **AccessDeniedException** | esperado (privilégio mínimo), não é problema |
| `DescribeKey` em `us-east-1` | **NotFoundException** | região errada: a chave vive em **us-east-2** |

Duas conclusões:

1. **A credencial está correta e chega ao KMS** — a chamada é autenticada e
   autorizada até o nível de IAM; o que falta é a política.
2. **A região do arquivo estava divergente da região da chave** (`AWS_REGION`
   `us-east-1`, CMK em `us-east-2`). O harness passou a derivar a região do
   próprio ARN da chave (`_region_from_arn`), então esse erro não volta a
   mascarar um `AccessDenied` como "chave inexistente".

## Correção necessária (duas camadas)

No KMS, a **key policy** é a autoridade final: sem uma declaração que permita o
principal, nenhuma IAM policy concede acesso. Por isso as duas peças abaixo são
necessárias — a ordem não importa, mas faltar uma mantém o `AccessDenied`.

### 1. Key policy — adicionar esta declaração

Console → KMS → Customer managed keys → a chave → *Key policy* → *Edit* →
adicionar ao array `Statement`:

```json
{
  "Sid": "AllowZiaVaultUser",
  "Effect": "Allow",
  "Principal": { "AWS": "arn:aws:iam::034926093592:user/Manus-ZiaV17" },
  "Action": [
    "kms:DescribeKey",
    "kms:Encrypt",
    "kms:Decrypt",
    "kms:GenerateDataKey"
  ],
  "Resource": "*"
}
```

### 2. IAM policy do usuário — anexar esta policy inline

Console → IAM → Users → `Manus-ZiaV17` → *Add permissions* → *Create inline
policy* → JSON:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ZiaVaultEnvelopeOnly",
      "Effect": "Allow",
      "Action": [
        "kms:DescribeKey",
        "kms:Encrypt",
        "kms:Decrypt",
        "kms:GenerateDataKey"
      ],
      "Resource": "arn:aws:kms:us-east-2:034926093592:key/68854ab3-c296-47b3-857a-4d0e11148227"
    }
  ]
}
```

Notas de privilégio mínimo:

- `kms:Decrypt` **não** aceita restrição por `EncryptionContext` em policy de
  identidade (o contexto é avaliado no ciphertext), então a limitação vem do
  escopo `Resource` a uma única CMK.
- Não são necessárias `kms:CreateKey`, `kms:ScheduleKeyDeletion`, `kms:PutKeyPolicy`
  nem `kms:ListKeys` para o cofre operar.
- Rotação: `kms:EnableKeyRotation` é opcional; se quiser rotação automática
  gerenciada pela AWS, adicione apenas essa ação.

## Como validar depois de aplicar

```bash
set -a && . /home/ubuntu/.zia/aws-kms.env && set +a   # credenciais (modo 600, fora do repo)
cd /home/ubuntu/zia && source .venv/bin/activate
python scripts/homologation/aws_kms_audit.py; echo "EXIT=$?"
```

Esperado: `{"status": "PASSED", ...}` com `EXIT=0` e cinco verificações
(`DescribeKey`, roundtrip, rejeição de contexto errado, store durável com
rotação de versão, ausência de plaintext no banco).

Em seguida, para tirar a credencial da exchange do `.env`:

```bash
python scripts/homologation/b2_credentials_probe.py   # segue PASSANDO no modo ambiente
# e o gate de produção passa a exigir cofre:
ZIA_AWS_KMS_KEY_ID=... CREDENTIAL_VAULT_BACKEND=aws-kms EXCHANGE_CREDENTIAL_SOURCE=auto ...
```

## Estado atual do B3

**BLOCKED por política**, não por código nem por credencial. O código do cofre,
o store durável, a migração e o harness estão completos; falta apenas a
declaração de permissão acima para o harness sair de `FAILED
(AccessDeniedException)` para `PASSED`.
