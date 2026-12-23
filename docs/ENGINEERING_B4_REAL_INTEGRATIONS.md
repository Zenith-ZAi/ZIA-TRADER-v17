# ENGINEERING_B4_REAL_INTEGRATIONS

Evidência das integrações **reais** da B4: AWS KMS (cofre) e Binance Spot
Testnet (validação de credencial).
Atualizado: 2026-12-06 · Sandbox Manus (`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9`).

> **Status: PASSED.** As credenciais foram herdadas dos arquivos
> `KMS-IAM-KEYS.txt` e `Sandbox-Testnet-v3.txt`, importadas para `~/.aws` e
> `~/.zia/b4.env` (600) e os 7 testes reais passaram. A execução revelou e
> corrigiu um defeito real no store SQL do cofre (ver §5).

---

## 1. Herança e validação das credenciais

```text
$ python .engineering/import_b4_credentials.py \
    /home/ubuntu/upload/KMS-IAM-KEYS.txt /home/ubuntu/upload/Sandbox-Testnet-v3.txt
credentials: /home/ubuntu/.aws/credentials (600)
env: /home/ubuntu/.zia/b4.env (600)
token_temporario=False
kms_key_id=arn:aws:…8227
binance_testnet=presente
sts=OK account=*** arn=arn:aws:…aV17
aws_region=us-east-1 kms_region=us-east-2
kms=OK enabled=True key_usage=ENCRYPT_DECRYPT key_state=Enabled
binance_testnet=OK http=200 bytes=34093
```

Observações:

- A credencial AWS é da região `us-east-1`, mas a CMK está em `us-east-2`; o
  importador (como `AwsKmsClient.region_from_key_arn`) deriva a região do ARN.
- Nenhum valor secreto é impresso; o key id aparece mascarado.
- Os arquivos ficam fora do repositório e com permissão `600`.

Alcance verificado mesmo antes da importação:

| Verificação | Resultado |
| --- | --- |
| `GET https://testnet.binance.vision/api/v3/ping` | HTTP 200 |
| `GET https://testnet.binance.vision/api/v3/time` | `{"serverTime":1796588441336}` |
| `https://kms.us-east-2.amazonaws.com/` | HTTP 404 na raiz (serviço ativo) |

---

## 2. Resultado da evidência real

```text
$ python scripts/homologation/b4_real_evidence.py
executando: .venv/bin/python -m pytest -q -rs tests/test_aws_kms_integration.py tests/test_b4_real_integrations.py
.......                                                                  [100%]
7 passed, 1 warning in 7.46s
resultado_real= PASSED
```

| Teste | Chamada real | Status |
| --- | --- | --- |
| `test_real_kms_context_binding` (B3) | KMS encrypt/decrypt com contexto; contexto errado rejeitado | PASSED |
| `test_real_kms_envelope_vault_with_durable_store` (B3) | Envelope KMS + store durável v1/v2, sem plaintext | PASSED |
| `test_real_kms_exchange_vault_roundtrip_and_context_binding` | `ExchangeCredentialVault` + `SqlExchangeCiphertextStore` | PASSED |
| `test_real_kms_credential_service_end_to_end` | Serviço B4 + KMS real: create, resolve, revoke; sem plaintext no SQLite | PASSED |
| `test_real_binance_testnet_validation` | HMAC SHA-256 em `/api/v3/account`; `passed=true`, `account_identity` | PASSED |
| `test_real_binance_testnet_rejects_wrong_key` | Chave inválida recusada (400/401) | PASSED |
| `test_real_full_stack_create_and_validate_credential` | `create_app` + SQLite + KMS + testnet: POST create → validate `active` → list → revoke | PASSED |

Suíte completa com as credenciais carregadas:

```text
642 passed, 11 skipped, 2 warnings in 87.54s (0:01:27)
```

Os 11 skips são apenas Redis real (`ZIA_REDIS_TEST_URL` ausente). Sem
credenciais, os 7 testes reais voltam a `SKIPPED` com motivo explícito
(verificado em ambiente limpo com `AWS_SHARED_CREDENTIALS_FILE=/nonexistent`).

---

## 3. Fluxo de herança (repetível)

1. Anexar arquivo(s) com:

```text
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_REGION=us-east-1
AWS_SESSION_TOKEN=...            # opcional
ZIA_AWS_KMS_KEY_ID=arn:aws:kms:us-east-2:034926093592:key/68854ab3-c296-47b3-857a-4d0e11148227
BINANCE_TESTNET_KEY=...
BINANCE_TESTNET_SECRET=...
```

2. Importar (aceita um ou vários arquivos):

```bash
python .engineering/import_b4_credentials.py aws.txt binance.txt
```

3. Rodar a evidência real:

```bash
python scripts/homologation/b4_real_evidence.py
```

4. Rodar a suíte completa:

```bash
unset DATABASE_URL
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"
PYTHONPATH=.:tests python -m pytest -q
```

---

## 4. Critérios de aceite × resultado

| Item | Aceite | Resultado |
| --- | --- | --- |
| KMS real | 2 testes B3 + 2 B4 verdes, sem SKIPPED | PASSED (4/4) |
| Binance Testnet | 3 testes B4 verdes (válida, inválida, full stack) | PASSED (3/3) |
| Segurança | Sem segredo impresso; arquivos `600`; fora do Git | PASSED |
| Suíte | 0 SKIPPED de B4/B3 | PASSED (somente Redis externo) |
| Relatórios | Evidência atualizada com saída literal | PASSED |

---

## 5. Defeito real encontrado e corrigido

**Sintoma:** os três testes B4 com KMS real falhavam com
`VaultError: store de ciphertext indisponível (AttributeError)`.

**Causa:** `SqlExchangeCiphertextStore._run` usava `operation.user_id`, mas
`operation` é uma função local — o atributo não existe. O caminho com store
SQL nunca era exercitado porque os testes B4 injetavam `MemoryVault`; somente a
execução real com AWS KMS o atingiu.

**Correção:** `_run(session, operation, user_id)` recebe o dono explicitamente
(`context.user_id`) em `get`, `put` e `delete`.

**Regressão:** `tests/test_b4_credentials.py::test_durable_sql_ciphertext_store_path_with_real_cipher`
usa `MemoryKms` + `SqlExchangeCiphertextStore` reais (sem AWS) e cobre o
caminho, além de confirmar ausência de plaintext e remoção do ciphertext na
revogação.

---

## 6. Arquivos

| Arquivo | Função |
| --- | --- |
| `.engineering/import_b4_credentials.py` | Importa e sonda STS/KMS/Binance; aceita múltiplos arquivos |
| `scripts/homologation/b4_real_evidence.py` | Executa os testes reais com `~/.zia/b4.env` |
| `tests/test_b4_real_integrations.py` | 5 testes reais, SKIPPED sem credencial |
| `tests/b4_support.py::MemoryKms` | KMS falso para o teste de regressão |
| `security/user_credential_vault.py` | Correção do `_run` do store SQL |

Nenhum commit, push ou deploy foi realizado.

---

## 7. User-data stream e Redis (2026-12-08)

O runner `scripts/homologation/b4_real_evidence.py` passou a carregar também
`~/.zia/redis.env` e a executar as suítes de user-data stream, Redis real e rate
limit distribuído. Resultado: **31 passed**, `resultado_real= PASSED`.

### 7.1 WebSocket API no lugar do listenKey REST

`POST https://testnet.binance.vision/api/v3/userDataStream` respondeu
**HTTP 410 (Gone)**, com corpo nginx, enquanto `/api/v3/time` respondeu 200. O
endpoint REST de listenKey não existe mais na Testnet.

A alternativa documentada pela Binance, `userDataStream.subscribe.signature`,
foi validada contra a Testnet: a conexão em
`wss://ws-api.testnet.binance.vision/ws-api/v3` com HMAC-SHA256 de `apiKey`,
`recvWindow` e `timestamp` respondeu `status=200` e `subscriptionId=0`. O módulo
`execution/user_data_stream.py` implementa esse fluxo; o teste real abre a
sessão, confirma a assinatura e encerra sem enviar ordens.

A mainnet (`api.binance.com`) responde 451 a partir deste Sandbox por restrição
geográfica; por isso a evidência de assinatura é da Testnet. O host é fixado por
ambiente e não há fallback para host local fora de desenvolvimento.

### 7.2 Redis real

Redis 7.0.15 em `127.0.0.1:6379`, banco 15, `PING` → `PONG`. Os 11 testes de
`RedisCache` e os 6 testes de rate limit com Redis real passaram; o caminho de
skip (`ZIA_REDIS_DISABLE=1`) continua reportando 11 SKIPPED. Detalhes em
`ENGINEERING_REDIS_TEST_EVIDENCE.md`.

### 7.3 Execução live

A mainnet responde 451 no Sandbox, então nenhuma ordem real foi enviada. A
evidência de live é de construção e bloqueio: o adapter mainnet é construído com
a credencial do cofre somente após gate + armadura + risco, e o POST é recusado
pelo kill switch no teste. Live segue desligado por política.
