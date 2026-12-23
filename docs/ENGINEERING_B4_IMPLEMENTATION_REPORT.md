# ENGINEERING_B4_IMPLEMENTATION_REPORT

Fase **B4 — multi-user identity, authentication & exchange credential security**
Repositório: `Zenith-ZAi/ZIA-TRADER-v17` · branch `master` · HEAD de baseline
`649a763` (B3 homologado) · Alembic head anterior `d4b8f1c7a2e5` → **novo head
`b4f7c2e9a1d8`**.
Ambiente: Sandbox Manus (`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9`), PostgreSQL 16
local, Python 3.12, `.venv` sincronizado por `requirements.lock`.

> **Restrições cumpridas:** nenhum commit, nenhum push, nenhum deploy. Nenhuma
> fase posterior foi iniciada. Live trading permanece desligado por padrão.

---

## 1. O que a B4 entrega

A B4 transforma o backend de uma autenticação de usuário único baseada em
ambiente (`AUTH_MODE=env`/`demo`) em uma identidade **multi-usuário persistida em
banco**, com sessões revogáveis, MFA opcional, recuperação de senha, auditoria e
credenciais de exchange **por usuário**, cifradas em cofre KMS, com isolamento
por proprietário (filtro de backend + Row Level Security no PostgreSQL) e um
gate de live fechado por padrão.

Princípios mantidos da diretiva:

- Multi-usuário **dentro do modelo single-tenant** aprovado na B8 (não há
  isolamento por tenant; `TENANT_MODE=multi` continua recusado).
- O backend é a autoridade: o frontend nunca decide papel, dono ou permissão.
- Segredos nunca são persistidos em claro; não há token em `localStorage` (a API
  não expõe refresh token em JSON; ele viaja em cookie `HttpOnly`).
- Componentes B3 aprovados (cofre KMS, adapter Binance, RiskManager, AI voting)
  foram preservados; as mudanças neles são compatíveis e documentadas na §8.
- Fail-closed: sem configuração endurecida não há boot em produção/staging; sem
  autorização aprovada não há live; sem `app.user_id` o RLS devolve zero linhas.
- Nenhuma rota alternativa de execução foi criada.

---

## 2. Inventário de código

### 2.1 Módulos novos

| Módulo | Responsabilidade |
| --- | --- |
| `security/passwords.py` | Argon2id com parâmetros explícitos (memory 65536 KiB, time 3, parallelism 4), política de senha, comparação constante. |
| `security/totp.py` | TOTP (RFC 6238) para MFA, janela curta, código de uso único por passo. |
| `security/session_tokens.py` | Refresh opaco (32 bytes), CSRF token, SHA-256 de tokens, pseudonimização de IP/User-Agent. |
| `security/jwt_utils.py` (revisado) | JWT HS256 com `iss`/`aud`, `typ` (`access`/`mfa`), `sid`, `ver`, `jti`; captura `JWTError` e `JWSError`. |
| `security/db_scope.py` | `apply_user_scope(session, user_id)` → `SET LOCAL app.user_id`, base do RLS. |
| `security/scoped_cipher.py` | Cifra de segredos de usuário (MFA) com contexto vinculado ao usuário. |
| `security/user_credential_vault.py` | `ExchangeSecretContext` e `build_exchange_credential_vault` (backend AWS KMS, sem fallback silencioso). |
| `security/user_secret_store.py` | Persistência de ciphertext por usuário (`user_secret_ciphertext_v1`), versão e rotação. |
| `security/identity.py` | `AuthService`: registro (só bootstrap/admin), login, lockout, MFA, refresh rotativo com detecção de reuso, logout, troca/reset de senha, sessões, papéis/status, auditoria. |
| `security/exchange_credential_service.py` | CRUD de credenciais por dono, versão otimista, validação de status, revogação com remoção do ciphertext, `resolve_for_execution`/`for_validation`, auditoria sem segredo. |
| `security/exchange_connection_manager.py` | Validação assinada (HMAC SHA256) com pinning de host por ambiente, timeouts, recusa de redirect/HTTP claro, mapeamento de erro sem vazar corpo da resposta. |
| `execution/live_gate.py` | `LiveGate`: decisão por usuário, solicitação, aprovação por admin com expiração, revogação, desligamento emergencial global e por usuário. |
| `core/execution_identity.py` | `ExecutionIdentity` (usuário, credencial, ambiente, exchange) e `ExecutionConnectorFactory` (testnet/demo via `settings.model_copy`; live sempre bloqueado). |
| `execution/ws_foundation.py` | `StreamConfig` com pinning de host, `BinancePublicStream` com heartbeat, backoff exponencial, limite de reconexões e contagem de mensagens inválidas. |
| `api/routers/identity.py` | Rotas `/auth/*`: login, MFA, refresh, logout, `/me`, sessões, senha, MFA, administração de usuários. |
| `api/routers/exchange_credentials.py` | Rotas `/exchange-credentials/*`: metadados apenas, validação assinada, ownership com 404. |
| `api/routers/live_admin.py` | Rotas `/admin/live/*`: decisão, autorização, emergência. |
| `migrations/versions/b4f7c2e9a1d8_identity_and_exchange_credentials_v1.py` | 12 tabelas, constraints, índices, RLS `FORCE` e 8 policies. |
| `scripts/sandbox/b4_smoke.py` | Smoke ad-hoc SQLite (`B4 SMOKE OK`). |

### 2.2 Alterações em código existente

| Arquivo | Mudança |
| --- | --- |
| `database.py` | 12 modelos B4; `_CREDENTIAL_UUID_CHECK` canônico; `status` de credencial com 24 caracteres (comporta `pending_validation`); índice parcial com `text()`. |
| `config/settings.py` | Bloco B4: política de senha/sessão, cookies, issuer/audience, MFA, reset, Argon2, validação de conexão, gate live, emergência, WebSocket. |
| `config/startup_validation.py` | `AUTH_MODE=database` exige cookie `Secure`, `SameSite` lax/strict, registro fechado, reset token fechado, `CREDENTIAL_VAULT_BACKEND=aws-kms`, `EXCHANGE_CREDENTIAL_SOURCE=vault`, TTLs válidos; live/mainnet continua proibido. |
| `api/dependencies.py` | `get_auth_service`, `get_credential_service`, `get_live_gate`, `get_connection_manager`, `get_current_principal`; `get_current_user` com modo database. |
| `api/application.py` | `_build_b4_services` no lifespan (SessionLocal real), `app.state.*`, inclusão dos 3 routers; estado inicial `None` (503 quando ausente). |
| `api/routers/operations.py` | `/order` e `/order/confirm` propagam `user_id`. |
| `execution/order_manager.py` | `PendingOrder.user_id`; `confirm(token, approved, *, user_id)` recusa dono diferente **sem consumir** o token; `pending(user_id=)`; `submit(..., user_id)` propaga ao confirm. |
| `execution/exchange_connector.py` | `from_adapter` e tipagem `Any` para adapters por identidade. |
| `security/jwt_utils.py` | Documentação, `iss`/`aud` opcionais, defaults centralizados. |
| `requirements.txt` / `requirements.lock` | `argon2-cffi==25.1.0`; lock reconstruído a partir do HEAD com apenas o bloco argon2 inserido (`uv pip sync` + `uv pip check` OK; teste de lock verde). |
| `tests/test_application_factory.py` | Contrato de rotas com as 33 rotas B4. |
| `tests/test_client_scope.py` | Head esperado `b4f7c2e9a1d8`. |
| `tests/test_database_migrations.py` | Fixture legado remove tabelas B4; teste PostgreSQL de ciclo completo usa banco dedicado `zia_b4_mig` (isolamento contra fixtures de backup/RLS). |
| `tests/test_final_safety_gates.py` | Fake `submit` aceita `user_id`; expectativa inclui papel `trader`. |

---

## 3. Modelo de dados (12 tabelas)

`app_user_v1`, `auth_session_v1`, `auth_refresh_token_v1`, `auth_login_attempt_v1`,
`auth_audit_event_v1`, `password_reset_v1`, `user_mfa_v1`,
`user_secret_ciphertext_v1`, `exchange_credential_v1`,
`exchange_credential_ciphertext_v1`, `live_authorization_v1`,
`execution_control_v1`.

Destaques:

- PK UUID canônica (constraint `_CANONICAL_UUID_CHECK`; credencial usa
  `credential_id`).
- `auth_refresh_token_v1.token_hash` é SHA-256 **único**; o token opaco nunca é
  gravado.
- `auth_audit_event_v1` guarda apenas hash de IP/User-Agent e `detail_json` sem
  segredo.
- `exchange_credential_v1` guarda metadados e **referências** de ciphertext por
  versão (`key_version`, `secret_version`), nunca a chave/segredo.
- `exchange_credential_ciphertext_v1` guarda o envelope cifrado vinculado ao
  contexto `{user_id, exchange, environment, credential_id, secret_type}`.
- `execution_control_v1` usa `scope_key` (`global` ou `user:<uuid>`) para
  desligamento emergencial.

Detalhes de migração, RLS e rollback: `ENGINEERING_B4_DATABASE_MIGRATION_REPORT.md`.

---

## 4. API exposta (33 rotas novas)

### 4.1 `/auth`

| Método | Rota | Comportamento |
| --- | --- | --- |
| POST | `/auth/register` | Só com `AUTH_REGISTRATION_ENABLED=true` (dev); em produção fechado. |
| POST | `/auth/login` | Argon2id, lockout persistente, erro genérico; sucesso devolve access token e seta cookies. |
| POST | `/auth/mfa/verify` | Conclui login com MFA pendente. |
| POST | `/auth/refresh` | Cookie `zia_refresh` + header `X-CSRF-Token` = cookie `zia_csrf`; rotaciona refresh; reuso revoga a família. |
| POST | `/auth/logout` | Revoga sessão, limpa cookies. |
| GET | `/auth/me` | Principal do banco. |
| GET | `/auth/sessions` | Sessões do próprio usuário. |
| DELETE | `/auth/sessions/{id}` | Revoga sessão própria. |
| POST | `/auth/password/reset-request` | 202 sempre; token só retornado em dev. |
| POST | `/auth/password/reset-confirm` | Uso único, TTL, revoga sessões. |
| POST | `/auth/password/change` | Exige senha atual; revoga outras sessões. |
| POST | `/auth/mfa/enroll`, `/auth/mfa/confirm`, `/auth/mfa/disable` | TOTP com ciphertext por usuário. |
| GET/POST | `/auth/users` | Admin: listar/criar (bootstrap por admin). |
| PATCH | `/auth/users/{id}/status`, `/auth/users/{id}/role` | Admin: desativa/reativa e troca papel; revoga sessões/bump de versão. |

Cookies: `zia_refresh` (`HttpOnly`, `Secure` quando configurado, `SameSite` lax/strict,
`Path=/auth`) e `zia_csrf` (legível por JS, double-submit). Nenhum refresh token
em corpo de resposta.

### 4.2 `/exchange-credentials`

| Método | Rota | Comportamento |
| --- | --- | --- |
| POST | `/exchange-credentials` | Cria credencial; segredo vai direto ao cofre; resposta só metadados. |
| GET | `/exchange-credentials` | Lista do próprio usuário; admin pode usar `target_user_id`. |
| GET | `/exchange-credentials/{id}` | 404 para não-dono (não revela existência). |
| PUT | `/exchange-credentials/{id}/secret` | Rotação com `expected_version`; 409 em corrida. |
| PATCH | `/exchange-credentials/{id}` | Rótulo com `expected_version`. |
| DELETE | `/exchange-credentials/{id}` | Revoga, remove ciphertexts, mantém metadados. |
| POST | `/exchange-credentials/{id}/validate` | Resolve o par no servidor, valida assinado no ambiente da credencial e grava resultado. |

### 4.3 `/admin/live`

`GET /admin/live/decision` e `/me` (própria autorização), `POST /request`
(usuário), `GET /emergency/status`, `POST /emergency`, `GET /{user_id}`,
`POST /{user_id}/approve`, `POST /{user_id}/revoke` (admin). Emergência global
não pode ser reabilitada por API (exige reinício controlado).

---

## 5. Fluxos de segurança

1. **Login**: senha normalizada → Argon2id verify → lockout por janela/contador
   persistido → sessão server-side (`sid`, expiração relativa e absoluta) →
   access JWT 15 min (`sub`, `sid`, `typ=access`, `roles`, `ver`,
   `mfa_verified`, `jti`) → refresh opaco + CSRF. Falha incrementa contador em
   transação própria e **commita antes** de levantar erro.
2. **Refresh**: valida CSRF (cookie × header), busca por SHA-256; token ativo →
   marca `used`, emite novo par; token já usado → `reuse_detected`, revoga a
   família, **commita** e só então levanta `SessionInvalid`. Access token de
   refresh é recusado (`typ`).
3. **Autorização**: `get_current_principal` valida assinatura/exp/iss/aud, `typ`,
   existência da sessão, dono, status, expirações e `ver` do usuário. Bump de
   `token_version` ou desativação invalida imediatamente.
4. **MFA**: enrollment gera segredo TOTP cifrado por usuário; login exige
   `mfa_verified` quando ativo (e para admin se `AUTH_REQUIRE_MFA_FOR_ADMIN`).
5. **Reset de senha**: token aleatório com hash persistido, TTL, uso único;
   resposta sempre 202 (anti-enumeração); em dev o token pode ser retornado
   (`AUTH_PASSWORD_RESET_RETURN_TOKEN=true`, proibido em produção).
6. **Cofre**: `ExchangeCredentialService` monta `ExchangeSecretContext` completo;
   `build_exchange_credential_vault` usa AWS KMS (CMK documentada:
   `arn:aws:kms:us-east-2:034926093592:key/68854ab3-c296-47b3-857a-4d0e11148227`);
   falha do cofre desfaz a transação (metadados não ficam órfãos).
7. **Validação de conexão**: host fixo por ambiente (testnet/demo/live),
   `localhost` só fora de produção, HTTPS obrigatório fora de loopback, redirects
   recusados, timeout configurável, HMAC SHA256 do query string, erro mapeado em
   código sem corpo da exchange.
8. **Gate de live**: decisão exige flags legadas (`LIVE_TRADING_ENABLED`,
   `LIVE_MODE`, `LIVE_KILL_SWITCH`, `SHADOW_MODE_ENABLED`...),
   `EXCHANGE_LIVE_CONNECTION_ENABLED`, `LIVE_RISK_CONFIG_APPROVED`, autorização
   aprovada e não expirada, sem emergência global/por usuário.
9. **Execução**: `ExecutionConnectorFactory` monta adapter Binance com credencial
   do cofre por identidade para testnet/demo; **live é sempre recusado** nesta
   fase (o adapter mainnet B3 não aceita credencial por usuário).

---

## 6. Configuração (bloco B4)

Identidade: `AUTH_REGISTRATION_ENABLED`, `AUTH_PASSWORD_MIN_LENGTH`,
`AUTH_ACCESS_TOKEN_MINUTES=15`, `AUTH_REFRESH_TOKEN_DAYS=14`,
`AUTH_SESSION_ABSOLUTE_DAYS=30`, `AUTH_MAX_SESSIONS_PER_USER=10`,
`AUTH_LOGIN_MAX_FAILURES=5`, `AUTH_LOGIN_WINDOW_MINUTES=15`,
`AUTH_LOGIN_LOCKOUT_MINUTES=15`, `AUTH_COOKIE_SECURE`,
`AUTH_COOKIE_SAMESITE=lax`, `AUTH_COOKIE_DOMAIN`, `AUTH_TOKEN_ISSUER`,
`AUTH_TOKEN_AUDIENCE`, `AUTH_MFA_ENABLED`, `AUTH_REQUIRE_MFA_FOR_ADMIN`,
`AUTH_PASSWORD_RESET_TTL_MINUTES`, `AUTH_PASSWORD_RESET_RETURN_TOKEN`,
`AUTH_ARGON2_MEMORY_KIB/TIME_COST/PARALLELISM`.

Conexão/live/WS: `EXCHANGE_CREDENTIAL_VALIDATION_TIMEOUT_SECONDS=10`,
`EXCHANGE_LIVE_CONNECTION_ENABLED=false`, `LIVE_RISK_CONFIG_APPROVED=false`,
`EXECUTION_EMERGENCY_DISABLE=false`, `EXECUTION_SYSTEM_USERNAME`,
`EXCHANGE_WS_ENABLED=false`, `EXCHANGE_WS_HEARTBEAT_SECONDS=20`,
`EXCHANGE_WS_MAX_RECONNECT_ATTEMPTS=10`, `EXCHANGE_WS_BACKOFF_BASE_SECONDS=0.5`,
`EXCHANGE_WS_BACKOFF_MAX_SECONDS=30`.

Produção/staging com `AUTH_MODE=database` exige: `AUTH_COOKIE_SECURE=true`,
`SameSite` lax/strict, registro e reset-token fechados, TTLs em faixa,
`CREDENTIAL_VAULT_BACKEND=aws-kms`, `EXCHANGE_CREDENTIAL_SOURCE=vault`,
PostgreSQL/Redis persistentes, `REQUIRE_ALEMBIC_HEAD=true`, flags de execução
`false`, `LIVE_KILL_SWITCH=true`, `SHADOW_MODE_ENABLED=true`.

---

## 7. Testes

**106 testes B4** (100 unitários/API + 5 de integração real + 1 regressão do
store SQL), todos PASSED, em PostgreSQL 16 real + SQLite + AWS KMS real +
Binance Spot Testnet real:

| Arquivo | Qtd | Foco |
| --- | --- | --- |
| `test_b4_identity.py` | 12 | registro, lockout, status, papéis, claims, revogação, reset, troca de senha, MFA, auditoria |
| `test_b4_sessions.py` | 8 | cookies, erro genérico, CSRF+rotação, logout, reset/MFA/sessões via API, admin |
| `test_b4_credentials.py` | 9 | ownership, versão otimista, contexto do cofre, resolução, revogação, rollback de falha do cofre, sem plaintext |
| `test_b4_exchange.py` | 15 | HMAC, permissões, erros sem corpo, redirect, timeout, pinning, live fechado, servidor HTTP local real, fábrica de conector |
| `test_b4_live_gate.py` | 9 | flags fechadas, request/approve/allow, conflito, expiração, emergência global/por usuário, config endurecida |
| `test_b4_websocket.py` | 6 | pinning, parâmetros, mensagens, heartbeat, reconexão, desistência |
| `test_b4_core.py` | 4 | confirmação por dono, legado, filtro de pendentes, identidade de execução |
| `test_b4_rls_postgres.py` | 6 | RLS real com role não-superuser (`zia_b4_app`) |
| `test_b4_api.py` | 13 | app real `create_app` + SQLite: login/me/logout, credenciais, validação, live admin, modo database |
| `test_b4_security_static.py` | 18 | Argon2id, token só hasheado, JWT (alg none/tamper/exp/ver), contexto do cofre, bytes do banco, logs, config fail-closed |
| `test_b4_real_integrations.py` | 5 | **KMS AWS real** (roundtrip, contexto, serviço) e **Binance Testnet real** (HMAC, chave inválida, full stack API) |
| `test_b4_credentials.py` (novo caso) | +1 | Regressão do `SqlExchangeCiphertextStore` com KMS falso |

**Suíte completa com credenciais reais: `642 passed, 11 skipped`** (baseline B3:
534 passed, 13 skipped). Os 11 skips são apenas Redis real; KMS AWS e Binance
Testnet agora executam de verdade. Sem credenciais, os 7 testes reais voltam a
`SKIPPED` com motivo explícito. Evidência detalhada em
`ENGINEERING_B4_TEST_EVIDENCE.md` e `ENGINEERING_B4_REAL_INTEGRATIONS.md`.

---

## 8. Preservação da B3

- `RiskManager`, AI voting, `OrderManager` (sem mudança de contrato além de
  `user_id` opcional), gate de shadow, kill switch e `/token` legado permanecem.
- O adapter Binance B3 não foi reescrito: a fábrica apenas injeta a credencial do
  cofre via `settings.model_copy` para testnet/demo.
- A rota `/token` continua existindo; em `AUTH_MODE=database` ela responde 503
  com a mensagem histórica, e clientes usam `/auth/login` (teste explícito).
- Nenhum componente aprovado foi substituído sem necessidade documentada.

---

## 9. Limitações e itens NÃO IMPLEMENTADOS

| Item | Estado | Motivo |
| --- | --- | --- |
| ~~Execução live por usuário~~ | `IMPLEMENTED` (desligada por padrão) | Adapter mainnet aceita credencial do cofre por usuário; exige autorização, armadura durável por credencial e revisão de risco. Ver §14. |
| ~~Stream de user-data~~ | `IMPLEMENTED` | WebSocket API `userDataStream.subscribe.signature`; o REST de listenKey foi removido pela Binance (410). Ver §14. |
| ~~Validação contra Binance testnet real~~ | `PASSED` | Executada em 2026-12-06 com as chaves herdadas (`/account` HTTP 200, HMAC válido, chave inválida recusada, full stack). |
| ~~KMS AWS real nos testes B4~~ | `PASSED` | Executada em 2026-12-06 com a CMK `us-east-2` e credencial `us-east-1`; defeito do store SQL encontrado e corrigido. |
| Frontend/mobile | Fora do escopo | API é a autoridade; cookies e CSRF prontos para clientes. |
| ~~Rate limiting por IP/usuário~~ | `IMPLEMENTED` | Janela fixa no Redis compartilhada entre workers, fallback local auditável e `X-Forwarded-For` só com proxy confiável. Ver §14. |

---

## 10. Riscos residuais e recomendações

1. Manter live desligado até a decisão de produto; a fábrica por usuário agora
   aceita credencial do cofre, mas exige armadura explícita e revisão de risco.
2. Executar a suíte com credenciais AWS e chaves Binance testnet reais antes de
   homologar produção.
3. Manter `RATE_LIMIT_BACKEND=redis` em produção e monitorar `degraded` no
   health; WAF na borda continua recomendado.
4. Planejar rotação de refresh/cookies e monitorar `reuse_detected` na auditoria.

---

## 11. Conformidade com a diretiva B4

| Requisito | Evidência | Status |
| --- | --- | --- |
| Multi-user identity persistida | 12 tabelas + `AuthService` + testes | PASSED |
| Sessões revogáveis com JWT curto | `sid` + `ver` + testes de revogação | PASSED |
| Refresh rotativo com detecção de reuso | `test_refresh_requires_csrf_and_rotates` | PASSED |
| CSRF double-submit | cookie `zia_csrf` + header | PASSED |
| Argon2id | `test_argon2id_hashing_and_salts` | PASSED |
| MFA TOTP | identity + sessions (cipher injetável) | PASSED |
| Reset/troca de senha | identity + sessions | PASSED |
| Credenciais por usuário no cofre | 9 testes de credenciais | PASSED |
| Contexto KMS completo | `test_vault_context_binds_*` (2 arquivos) | PASSED |
| Sem segredo em claro | bytes do SQLite + logs + auditoria | PASSED |
| Ownership com 404 | API + serviço | PASSED |
| RLS no PostgreSQL | 6 testes com role não-superuser | PASSED |
| Live desabilitado por padrão | gate + config + API | PASSED |
| Sem nova rota de execução | apenas `/order` legado, com `user_id` | PASSED |
| KMS real | 4 testes reais verdes (B3+B4) | PASSED |
| Binance Testnet real | 3 testes reais verdes | PASSED |
| Regressão do store SQL | teste com KMS falso + store real | PASSED |

---

## 12. Como reproduzir

```bash
cd ~/work/ZIA-TRADER-v17
source .venv/bin/activate
unset DATABASE_URL   # evita herdar URL manual de sessões anteriores
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"
PYTHONPATH=.:tests python -m pytest -q
```

Resultado atual com `~/.zia/b4.env` carregado: `642 passed, 11 skipped`.
Sem credenciais: os 7 testes reais ficam `SKIPPED` com motivo explícito.

**Nenhum commit, push ou deploy foi realizado. B5 não foi iniciada.**


---

## 13. Integrações reais (2026-12-06)

- Credenciais herdadas dos arquivos `KMS-IAM-KEYS.txt` e
  `Sandbox-Testnet-v3.txt`, importadas para `~/.aws` e `~/.zia/b4.env` (600).
- `sts:GetCallerIdentity` OK; `kms:DescribeKey` OK (`Enabled`,
  `ENCRYPT_DECRYPT`, `us-east-2` derivado do ARN); Binance testnet `/account`
  HTTP 200.
- `scripts/homologation/b4_real_evidence.py`: **7 passed** (2 B3 + 5 B4).
- Defeito real corrigido: `SqlExchangeCiphertextStore._run` usava
  `operation.user_id` inexistente; agora recebe `context.user_id`. Coberto por
  teste de regressão sem AWS.
- Detalhes: `docs/ENGINEERING_B4_REAL_INTEGRATIONS.md`.

---

## 14. Fechamento de B4-LIVE, B4-WS e B4-RL (2026-12-08)

Os três itens que constavam como BLOCKED/NOT IMPLEMENTED/PARTIAL foram implementados e testados. A suíte completa fechou em **677 passed, 0 skipped**, com Redis real, AWS KMS real e Binance Testnet real.

### 14.1 B4-LIVE: execução live por usuário com armadura durável

O adapter mainnet passou a aceitar `credentials` do cofre (`BinanceMainnetAdapter(settings, credentials=...)`), mantendo as travas próprias: flags live, kill switch, shadow mode, `client_order_id` obrigatório e POST restrito a endpoints homologados.

`ExecutionConnectorFactory.build()` para ambiente live agora exige, nesta ordem: decisão positiva do `LiveGate`, linha de armadura válida em `live_execution_arm_v1` para o par (usuário, credencial), `LIVE_RISK_CONFIG_APPROVED=true` e, se fornecido, um `risk_guard` que aprove a identidade. A armadura tem TTL máximo de 24h, é revogável e persiste em banco: reinício do processo não rearma nada. A tabela nova é criada pela revisão `b4d2e4f6a8c0`, com FK para `app_user_v1` e `exchange_credential_v1`.

A API ganhou `GET/POST/DELETE /admin/live/arm`. O POST só arma credencial `live` ativa do próprio usuário e exige autorização live aprovada; credencial testnet é recusada. Nenhuma rota nova de envio de ordem foi criada: a fábrica por identidade continua sendo o único caminho para um conector.

### 14.2 B4-WS: user-data stream pela WebSocket API

O REST de `listenKey` foi removido pela Binance: `POST /api/v3/userDataStream` responde HTTP 410 na Testnet (nginx). O módulo `execution/user_data_stream.py` foi implementado sobre o mecanismo atual, `userDataStream.subscribe.signature` em `wss://ws-api.<ambiente>/ws-api/v3`, com HMAC-SHA256 de `apiKey`, `recvWindow` e `timestamp`.

A resposta precisa ter `status=200` e `subscriptionId` antes de qualquer evento; o valor numérico `0` é aceito (um defeito inicial o tratava como ausente e foi corrigido). Eventos são deduplicados, a sessão é reassinada após `eventStreamTerminated`/`listenKeyExpired`, a reconexão tem backoff limitado e apiKey/secret/assinatura nunca aparecem em logs ou `repr`. A credencial vem do cofre, no ambiente da própria credencial.

### 14.3 B4-RL: rate limit distribuído por IP e usuário

`security/distributed_rate_limiter.py` implementa janela fixa atômica no Redis (`INCR` + `PEXPIRE` em Lua), com chave `prefixo:escopo:sha256(cliente)[:24]`. O middleware usa o mesmo contador em todos os workers quando `RATE_LIMIT_BACKEND=redis`; sem Redis, cai para o contador local e marca `degraded` no health.

O header `X-Forwarded-For` deixou de ser confiado por padrão: só é usado com `RATE_LIMIT_TRUST_PROXY=true`, eliminando o bypass em que o cliente forjava um IP por requisição. `retry_after` lê o TTL sem consumir cota. Em produção, o boot exige `RATE_LIMIT_BACKEND=redis` e `RATE_LIMIT_REDIS_URL` válido.

### 14.4 Testes e evidência

| Arquivo | Testes | Resultado |
| --- | --- | --- |
| `tests/test_b4_live_execution.py` | 11 | PASSED |
| `tests/test_b4_user_data_stream.py` | 6 (5 unitários + 1 assinatura real na Testnet) | PASSED |
| `tests/test_b4_distributed_rate_limit.py` | 7 (6 com Redis real + fallback) | PASSED |
| `tests/test_redis_real_service.py` | 11 | PASSED |
| `scripts/homologation/b4_real_evidence.py` | 31 (KMS, Testnet, WS, Redis, RL) | PASSED |

O teste de ordem mainnet força o kill switch antes do `place_order`, então nenhum POST real é enviado. A mainnet responde 451 a partir deste Sandbox (restrição geográfica), e live permanece desligado por política; por isso não há teste de ordem real, e isso está registrado como decisão, não como sucesso.

Evidência detalhada em `ENGINEERING_B4_REAL_INTEGRATIONS.md` §7 e `ENGINEERING_REDIS_TEST_EVIDENCE.md`. Nenhum commit, push ou deploy foi feito; B5 não foi iniciada.
