# B3 — Auditoria contra AWS KMS real

Data: 2026-11-30 · Status: **harness pronto; execução BLOQUEADA por ausência de
conta/credencial AWS**

## Objetivo

Produzir a evidência externa que falta para tirar o cofre de `IMPLEMENTED` e
levá-lo a `APPROVED`: provar, contra o KMS real, que o envelope encryption
amarra o ciphertext à credencial, que o store durável não guarda plaintext e que
a rotação versiona sem reiniciar processo.

## Pré-requisitos (todos do proprietário)

| Item | Como fornecer | Situação |
| --- | --- | --- |
| Chave KMS simétrica gerenciada pelo cliente | ARN em `ZIA_AWS_KMS_KEY_ID` | ausente |
| Credencial AWS com `kms:Encrypt`, `kms:Decrypt`, `kms:DescribeKey` | cadeia padrão do boto3 (env, perfil ou role) | ausente |
| Região | `ZIA_AWS_KMS_REGION` (ou `AWS_REGION`) | ausente |
| CloudTrail com eventos de dados do KMS | habilitado na conta | não verificável daqui |
| Plano de rotação assinado | documento do proprietário | ausente |

Verificação feita no Sandbox: `AWS_*` ausente do ambiente, `~/.aws` inexistente,
`boto3.session.Session().get_credentials()` retorna `None`. Nenhuma chamada ao
KMS foi tentada, porque não havia com o que autenticar.

Rede verificada: `https://kms.sa-east-1.amazonaws.com` e
`https://kms.us-east-1.amazonaws.com` respondem deste Sandbox (HTTP 404 na raiz,
comportamento normal do endpoint). Ou seja, o único impedimento é credencial,
não conectividade.

## Harness entregue

**`scripts/homologation/aws_kms_audit.py`** — executa cinco verificações e
imprime JSON de evidência sem plaintext e sem credencial:

1. `DescribeKey`: chave existe, `KeyState=Enabled`, `KeyManager=CUSTOMER`.
2. `encrypt` → `decrypt` com `EncryptionContext` (`provider`/`credential`).
3. `decrypt` com contexto diferente **deve falhar** (prova de AAD).
4. `EnvelopeVault` + `SqlCiphertextStore`: `put`, `resolve`, `rotate`, versão
   incrementada.
5. Varredura do arquivo SQLite do store: o plaintext **não** pode aparecer.

Códigos de saída: `0` aprovado, `1` falha, `2` bloqueado por configuração
ausente. Estado atual: `exit=2` com `{"status":"BLOCKED","reason":"ZIA_AWS_KMS_KEY_ID
ausente; nenhuma chamada ao KMS foi feita"}`.

**`tests/test_aws_kms_integration.py`** — dois testes gated: sem
`ZIA_AWS_KMS_KEY_ID` e credencial, ficam `SKIPPED` com a razão explícita. Pular
**não** aprova B3; é apenas o registro de que a evidência externa não existe.

## Como executar quando as credenciais existirem

```bash
export ZIA_AWS_KMS_KEY_ID="arn:aws:kms:sa-east-1:<conta>:key/<id>"
export ZIA_AWS_KMS_REGION="sa-east-1"
python scripts/homologation/aws_kms_audit.py
python -m pytest -q tests/test_aws_kms_integration.py
```

## Critérios para declarar B3 `APPROVED`

- [ ] `aws_kms_audit.py` sai com código `0` e evidência arquivada
- [ ] testes de integração executados (não `SKIPPED`) e verdes
- [ ] CloudTrail com `Encrypt`/`Decrypt` registrados para a chave
- [ ] plano de rotação assinado (frequência, janela, responsável, rollback)
- [ ] migração `d4b8f1c7a2e5` aplicada no ambiente de destino antes de ligar o cofre

Até lá, o cofre permanece fail-closed: sem chave, sem credencial ou sem tabela,
`resolve` levanta `VaultError` e nunca cai para variável de ambiente.
