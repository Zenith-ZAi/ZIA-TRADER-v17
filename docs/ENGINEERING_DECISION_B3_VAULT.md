# Decisão B3 — Backend do cofre de credenciais (pendente)

Data: 2026-11-29 · Status: **provedor escolhido: AWS KMS** (opção A)

Implementado: `security/kms_client.py` (`KmsClient`, `FakeKms`, `AwsKmsClient`)
e `security/envelope_vault.py` (`EnvelopeVault`, `CiphertextStore`,
`InMemoryCiphertextStore`, `SqlCiphertextStore`), com 22 testes dedicados.

**Fechado nesta rodada:** `boto3==1.43.62` declarado em `requirements.txt` e
travado no `requirements.lock` com hashes (boto3/botocore/s3transfer/jmespath),
instalado com o mesmo `uv pip sync --torch-backend cpu` do CI; store durável em
`credential_ciphertext_v1` (migração `d4b8f1c7a2e5`, sem coluna de plaintext,
downgrade bloqueado com linhas); erros de store normalizados em `VaultError`;
`build_vault` recusa store em memória em produção/staging.

**Ainda aberto para `APPROVED`:** teste de integração contra AWS KMS real
(exige conta/credencial), auditoria CloudTrail habilitada e plano de rotação
assinado. A integração com `execution/` é a unidade B2.

## O que já existe (não depende do provedor)

`security/credential_vault.py` define o contrato e a postura:

- `CredentialRef(provider, name)` — referência sem valor.
- `resolve(ref)` devolve o segredo; `status()` devolve metadados sem segredo.
- `UnavailableVault` é o default: qualquer resolução falha com `VaultUnavailable`.
- `build_vault(settings)` recusa `none`, `kms` (não homologado) e backend
  desconhecido; `memory-test` exige opt-in e é proibido em produção/staging.
- 10 testes provam a recusa por default e a ausência de vazamento em `repr`,
  `status()` e exceções.

O que falta é **um** backend real com envelope encryption, rotação e auditoria.

## Critérios de avaliação

1. **Chave fora do processo/host** (Zero-Trust: vazamento do filesystem não
   expõe segredo).
2. **Auditoria de acesso** por credencial e por identidade de serviço.
3. **Rotação** sem reiniciar o processo e sem downtime.
4. **Latência** aceitável no caminho de execução (cache com TTL curto e
   invalidação por versão).
5. **Custo operacional** e dependência de nuvem específica.
6. **Testabilidade** local sem nuvem (fake determinístico no CI).

## Opções

| Opção | Chave fora do host | Auditoria | Rotação | Dependência | Observação |
| --- | --- | --- | --- | --- | --- |
| A. AWS KMS (envelope) | sim | CloudTrail | sim | AWS | melhor se a VPS já roda em AWS; `kms:Decrypt` por role |
| B. GCP KMS | sim | Cloud Audit Logs | sim | GCP | equivalente ao A em outro provedor |
| C. HashiCorp Vault (Transit/KV) | sim | audit devices | sim | self-hosted | agnóstico de nuvem, mas exige operar Vault com HA e unseal |
| D. Arquivo cifrado com chave em env | não (chave no processo) | não | manual | nenhuma | **recusado**: viola critério 1 e é indistinguível de env hoje |

## Recomendação

**Opção A (AWS KMS com envelope encryption)** se a VPS for AWS; caso contrário
**Opção C (Vault Transit)**, por manter a chave fora do host e permitir auditoria
sem prender o projeto a um provedor. A opção D não deve ser implementada.

## Desenho mínimo para a próxima unidade (independente do provedor)

1. `KmsClient` (Protocol): `decrypt(ciphertext, context) -> bytes`,
   `describe_key() -> dict` — sem cache de plaintext além de TTL curto.
2. `EnvelopeVault(KmsClient, cache_ttl)` implementando `CredentialVault`, com
   AAD = `provider:name` para impedir troca de ciphertext entre credenciais.
3. Cache em memória com TTL e invalidação por `version`; nunca logar valor.
4. `FakeKms` determinístico para testes (sem nuvem), com auditoria em memória.
5. Rotação: `rotate(ref)` grava nova versão de ciphertext e invalida cache.
6. Só depois: integrar `execution/binance_adapter.py` e
   `execution/market_connector.py` para resolver credenciais via cofre, com
   fallback **negado** em produção (fail-closed) e permitido apenas em dev.

## Gate de aprovação

O backend só pode ser declarado `APPROVED` com: teste de integração contra o
provedor real (sandbox), prova de que o segredo não aparece em logs/erros,
auditoria de acesso habilitada e plano de rotação documentado. Sem isso, B3
permanece aberto mesmo com o código pronto.
