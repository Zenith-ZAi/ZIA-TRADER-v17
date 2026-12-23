# ENGINEERING_B4_SECURITY_AUDIT

Auditoria de segurança da Fase B4 — identidade multi-usuário, autenticação e
credenciais de exchange.
Baseline: `master @ 649a763` · novo Alembic head `b4d2e4f6a8c0`.
Data: 2026-12-04, atualizada em 2026-12-08 (Sandbox Manus).
Método: revisão de código, testes automatizados (incluindo RLS em PostgreSQL
real, servidor HTTP local real e servidor WebSocket local real) e inspeção direta
do banco (bytes e linhas).

Legenda: `PASSED` (controle implementado e testado com evidência real) ·
`PARTIAL` (implementado com cobertura parcial) · `SKIPPED` (teste não executado
por ausência de credencial/serviço) · `BLOCKED` (não implementável nesta fase) ·
`NOT IMPLEMENTED`.

---

## 1. Sumário executivo

- 18 ameaças avaliadas; **todas PASSED** após 2026-12-08. Rate limiting
  distribuído (B4-RL), execução live por usuário com armadura durável (B4-LIVE)
  e user-data stream via WebSocket API (B4-WS) foram implementados e testados;
  KMS AWS e Binance Testnet reais seguem verdes desde 2026-12-06.
- 141 testes B4 verdes (identity, sessions, credentials, exchange, live gate,
  live execution, WebSocket público e user-data, rate limit distribuído, Redis
  real, core, RLS, API e estáticos), incluindo AWS KMS real e Binance Spot
  Testnet real; nenhum segredo em claro encontrado
  nos bytes do SQLite, nos logs, na auditoria ou nas respostas da API.
- RLS `FORCE` validado em PostgreSQL 16 com role **não-superuser**, provando que
  o isolamento não depende do filtro da aplicação.
- Live permanece fechado por múltiplas camadas independentes.
- Nenhum commit, push ou deploy.

**Veredito:** os três itens que estavam abertos na B4 foram fechados em
2026-12-08. O rate limit por IP usa contador Redis compartilhado e ignora
`X-Forwarded-For` forjado por padrão; a execução live exige autorização
aprovada, armadura durável por credencial e revisão de risco; o user-data stream
usa a WebSocket API assinada, porque o REST de listenKey foi removido pela
Binance e responde 410. Live continua desligado por padrão. Não há achado
crítico ou alto em aberto.

---

## 2. Matriz de ameaças e controles

| # | Ameaça | Controle | Evidência (teste) | Status |
| --- | --- | --- | --- | --- |
| T1 | Roubo de senha em repouso | Argon2id (memory 65536, time 3, parallelism 4), salt único; nenhuma senha em claro | `test_argon2id_hashing_and_salts`, `test_database_bytes_never_contain_exchange_secret` | PASSED |
| T2 | Força bruta / credential stuffing | Lockout persistido por janela e contador, erro genérico (sem distinguir usuário inexistente) | `test_lockout_is_persisted_across_instances`, `test_generic_login_error_unknown_vs_wrong_password`, `test_wrong_password_returns_generic_error` | PASSED |
| T3 | Sequestro de sessão por refresh token | Refresh opaco 256 bits, só SHA-256 persistido, cookie `HttpOnly`/`Secure`/`SameSite`, `Path=/auth`; access JWT curto (15 min) | `test_refresh_token_is_only_stored_hashed`, `test_login_sets_hardened_cookies` | PASSED |
| T4 | Reuso de refresh token (token replay) | Rotação obrigatória; reuso detectado revoga a família **antes** de responder erro; revogação commitada | `test_refresh_requires_csrf_and_rotates` | PASSED |
| T5 | CSRF em refresh/logout | Double-submit: cookie `zia_csrf` (não HttpOnly) × header `X-CSRF-Token`; comparação constante | `test_refresh_requires_csrf_and_rotates` | PASSED |
| T6 | JWT forjado / alg none / expirado | Algoritmo fixo HS256, `iss`/`aud`, `typ=access`, `sid`, `ver`; `JWTError`/`JWSError` mapeados em `SessionInvalid` | `test_access_token_rejects_alg_none_tampering_and_expiry`, `test_access_token_claims_and_tampering` | PASSED |
| T7 | Token válido após troca de papel/desativação | `token_version` incrementado em troca de papel/senha; status `disabled` revoga sessões | `test_token_version_bump_invalidates_existing_tokens`, `test_role_change_bumps_token_version`, `test_disabled_account_and_status_revokes_sessions` | PASSED |
| T8 | MFA bypass | TOTP obrigatório quando ativo (e para admin quando configurado); segredo cifrado por usuário; login intermediário não emite sessão | `test_mfa_enrollment_and_login`, `test_mfa_login_flow_over_api` | PASSED |
| T9 | Enumeração de usuários por reset de senha | Resposta sempre 202; token só retornado em dev; token hasheado, TTL curto e uso único | `test_password_reset_flow`, `test_password_reset_over_api` | PASSED |
| T10 | Vazamento de segredo de exchange | Segredo só no cofre; API retorna metadados; `repr` sem valores; logs sem segredo; ciphertext removido na revogação | `test_create_is_owner_scoped_and_never_returns_secret`, `test_no_plaintext_persisted_anywhere`, `test_service_logs_never_contain_secrets`, `test_create_returns_metadata_only_and_never_echoes_secret` | PASSED |
| T11 | Confusão de contexto no cofre (trocar ciphertext entre usuários/ambientes) | Contexto `{user_id, exchange, environment, credential_id, secret_type}`; ciphertext vinculado ao contexto | `test_vault_context_binds_key_and_secret`, `test_vault_context_binds_user_exchange_environment_and_credential` | PASSED |
| T12 | Acesso a credencial de outro usuário | Ownership no serviço + 404 (não revela existência); admin só com `target_user_id` explícito; RLS `FORCE` no banco | `test_owner_isolation_and_admin_override`, `test_bob_cannot_update_or_revoke_alice_credential`, 6 testes RLS | PASSED |
| T13 | Vazamento de corpo/erro da exchange | Erros mapeados em código curto; corpo descartado; redirect recusado | `test_error_mapping_never_leaks_body`, `test_redirects_are_refused` | PASSED |
| T14 | SSRF via host de validação | Pinning de host por ambiente; HTTPS obrigatório; `localhost` só fora de produção | `test_host_pinning_rejects_wrong_host_and_plain_http`, `test_config_rejects_unpinned_hosts_and_insecure_remote` | PASSED |
| T15 | Live acidental | Flags legadas + `EXCHANGE_LIVE_CONNECTION_ENABLED` + `LIVE_RISK_CONFIG_APPROVED` + autorização aprovada + armadura durável por credencial + risk guard opcional + sem emergência | 9 testes de gate + 11 testes de `test_b4_live_execution.py` + `test_connector_factory_live_is_blocked` | PASSED |
| T16 | Boot inseguro em produção | Validação fail-closed de cookies, registro, reset, cofre KMS, fonte de credencial, TTLs, flags | `test_hardened_database_mode_config_passes`, `test_database_mode_config_fails_closed` (9 mutações), `test_production_database_auth_requires_hardened_configuration` | PASSED |
| T17 | Cofre KMS real | Implementação AWS KMS; roundtrip, contexto e store SQL | `test_aws_kms_integration.py` (2) + 2 testes B4 reais | PASSED |
| T18 | Rate limiting distribuído | Janela fixa atômica no Redis (`INCR`+`PEXPIRE` em Lua), por IP e usuário; chave é SHA-256 truncado; `X-Forwarded-For` só com proxy confiável; fallback local auditável | `test_b4_distributed_rate_limit.py` (7) + `test_redis_real_service.py` (11) | PASSED |

---

## 3. Análise detalhada

### 3.1 Senhas e sessões

- Argon2id é o único backend de hash; o hash inclui prefixo `$argon2id$` e o
  teste confirma salt distinto por hash e verificação correta.
- Política mínima configurável (12 por padrão); senha normalizada antes de
  hash/verificação.
- Falhas de login incrementam contador em transação separada, **commitada antes
  de levantar o erro** — um rollback acidental não zera o lockout.
- O lockout é persistido no banco, então múltiplas instâncias da API compartilham
  o mesmo estado (teste com duas instâncias).
- Sessões têm expiração relativa e absoluta; `AUTH_MAX_SESSIONS_PER_USER` limita
  sessões ativas por usuário.

### 3.2 Tokens

- Access JWT: HS256, 15 min, `sub`, `sid`, `typ`, `roles`, `ver`,
  `mfa_verified`, `jti`, `iss`, `aud`. A validação recusa `typ` diferente de
  `access`, sessão inexistente/revogada/expirada, usuário desativado e versão
  divergente.
- Refresh: 256 bits de entropia, nunca retornado em JSON, apenas cookie
  `HttpOnly`; armazenado como SHA-256 único. Rotação marca o anterior como `used`;
  reuso revoga toda a família.
- CSRF: o token CSRF acompanha o refresh no cookie `zia_csrf` (legível) e deve
  ser repetido no header; a comparação é de tempo constante.
- Não há token em `localStorage`: o frontend não recebe refresh em corpo e o
  cookie é `HttpOnly`.

### 3.3 MFA

- Segredo TOTP é cifrado por usuário (`user_secret_ciphertext_v1`) com cipher
  vinculado ao usuário; em produção o backend é KMS.
- Login com MFA ativo devolve apenas `mfa_token` (JWT curto, `typ=mfa`) e
  `mfa_required`; a sessão só é criada após `/auth/mfa/verify` válido.
- Códigos são validados em janela curta; segredo nunca é devolvido após o
  enrollment.

### 3.4 Recuperação e troca de senha

- Reset: token aleatório com hash persistido, TTL de 30 min, uso único; a
  resposta é sempre 202. O retorno do token só existe em desenvolvimento e é
  recusado no boot de produção.
- Troca autenticada exige a senha atual e revoga as demais sessões.

### 3.5 Credenciais de exchange e cofre

- Criação exige `AUTH_MODE=database`; o par é cifrado no cofre e o registro
  guarda apenas referências/versões.
- Contexto de criptografia é completo e imutável; um ciphertext não resolve em
  outro usuário, exchange, ambiente ou credencial.
- Falha do cofre desfaz a transação inteira: não sobram metadados sem segredo
  (teste de rollback).
- Revogação remove os ciphertexts e mantém o histórico de metadados para
  auditoria.
- A validação lê o segredo no servidor, chama o manager com pinning e grava
  `passed`/`failed`/`permissions_unverified`; o segredo nunca volta na resposta.
- `resolve_for_execution` recusa credencial revogada, inválida, não validada ou de
  ambiente diferente; `for_validation=True` é a única exceção, restrita à rota de
  validação e limitada a `pending_validation`/`active`/`invalid`.

### 3.6 Isolamento de dados

- Filtro de backend: toda consulta de credencial aplica `apply_user_scope` e
  `user_id`.
- RLS: `ENABLE` + `FORCE ROW LEVEL SECURITY` nas duas tabelas de credencial;
  policies `SELECT/INSERT/UPDATE/DELETE` comparam `user_id` com
  `current_setting('app.user_id', true)`. Sem `app.user_id`, o resultado é zero
  linhas (fail-closed). Superusuários ignoram RLS, por isso o teste usa a role
  `zia_b4_app` com apenas DML.
- 404 em vez de 403 para recurso de outro dono evita enumeração de IDs.

### 3.7 Live gate

O gate é defense-in-depth: mesmo com autorização aprovada, a decisão permanece
`allowed=false` enquanto qualquer flag global estiver fechada. Emergência global
não pode ser reabilitada por API.

A fábrica por identidade constrói o adapter mainnet apenas quando o gate permite,
existe armadura durável para aquele par (usuário, credencial), a armadura não
está revogada/expirada e `LIVE_RISK_CONFIG_APPROVED=true`. A armadura é uma linha
em `live_execution_arm_v1`, com TTL máximo de 24h; reinício não rearma nada. O
adapter continua fail-closed por conta própria (flags, kill switch, shadow,
`client_order_id` obrigatório e endpoints POST homologados). Nenhuma ordem real
foi enviada nos testes; o teste de bloqueio força o kill switch antes do POST.

### 3.9 Rate limiting distribuído (B4-RL)

O middleware aplica janela fixa atômica por IP e por token/usuário. No Redis, o
script Lua faz `INCR` e define `PEXPIRE` apenas no primeiro hit, então N workers
compartilham o mesmo contador. A chave é `prefixo:escopo:sha256(cliente)[:24]`;
IP e token em claro não são persistidos. `retry_after` lê o TTL sem incrementar
a cota. Com Redis indisponível, o limitador cai para o contador local, marca
`degraded` e loga o tipo do erro; em produção o boot exige backend Redis.

O header `X-Forwarded-For` era aceito de qualquer origem, o que permitia forjar
um IP por requisição e escapar do limite. Agora ele só é usado com
`RATE_LIMIT_TRUST_PROXY=true`, configuração que só faz sentido atrás de um proxy
que sobrescreve o header.

### 3.10 User-data stream (B4-WS)

O REST de `listenKey` foi removido: `POST /api/v3/userDataStream` responde
HTTP 410 na Testnet. O stream autenticado agora abre a WebSocket API
(`wss://ws-api.testnet.binance.vision/ws-api/v3`) e envia
`userDataStream.subscribe.signature` com HMAC-SHA256 de `apiKey`, `recvWindow` e
`timestamp`. A resposta precisa ter `status=200` e `subscriptionId` (inclusive
zero, que já causou um defeito corrigido) antes de processar eventos.

A credencial vem do cofre, no ambiente da própria credencial; a URL é fixada por
ambiente, com override apenas em desenvolvimento. A assinatura é recalculada a
cada reconexão, nunca persistida. Eventos `executionReport`,
`outboundAccountPosition` e `balanceUpdate` são deduplicados; a sessão é
reenviada após `eventStreamTerminated`/`listenKeyExpired`. Logs e `repr` não
contêm apiKey, secret ou assinatura.

### 3.8 Configuração e boot

`production_configuration_errors` cobre: `SECRET_KEY`, `DEMO_AUTH_ENABLED`,
`AUTH_MODE`, cookies, registro, reset-token, TTLs, cofre, fonte de credencial,
flags de execução, kill switch, shadow, persistência PostgreSQL/Redis, Alembic e
proibição de `BINANCE_MODE=live/mainnet`. As 9 mutações testadas geram erro
específico; a configuração endurecida gera lista vazia.

---

## 4. Achados

Nenhum achado **crítico** ou **alto** em aberto.

| ID | Severidade | Descrição | Ação |
| --- | --- | --- | --- |
| ~~F1~~ | Resolvido | Rate limit distribuído por IP/usuário com Redis (B4-RL), fallback local auditável e startup que exige Redis em produção. | — |
| ~~F2~~ | Resolvido | KMS real executado com a CMK `us-east-2`; 4 testes verdes. | — |
| ~~F3~~ | Resolvido | Binance Testnet real: `/account` 200, HMAC válido, chave inválida recusada, full stack `active`. | — |
| F6 | Média (defeito corrigido) | `SqlExchangeCiphertextStore._run` usava atributo inexistente e falhava só no caminho real. | Corrigido com `context.user_id`; regressão coberta sem AWS. |
| F4 | Baixa | `AUTH_PASSWORD_RESET_RETURN_TOKEN` existe para testes; risco mitigado por boot fail-closed. | Manter `false` em produção (validado). |
| F5 | Baixa | Revogação de sessão via `DELETE /auth/sessions/{id}` não tem teste de API específico (coberta no serviço e no logout). | Adicionar teste de API se desejado na B5. |
| F7 | Alta (corrigido) | `X-Forwarded-For` era confiado sem proxy: qualquer cliente forjava o header e escapava do limite por IP. | Só é aceito com `RATE_LIMIT_TRUST_PROXY=true`; teste cobre o header forjado. |
| F8 | Média (desenho) | REST de listenKey removido pela Binance (HTTP 410); manter o fluxo antigo deixaria o WS inoperante. | User-data migrado para `userDataStream.subscribe.signature` na WebSocket API, com assinatura por sessão. |

---

## 5. Conformidade com a diretiva B4

| Diretiva | Status |
| --- | --- |
| Nunca armazenar segredo em claro | PASSED |
| Nada de token/segredo em `localStorage` | PASSED (refresh só em cookie HttpOnly) |
| Backend é a autoridade | PASSED |
| `EXCHANGE_CREDENTIAL_SOURCE=vault` / `CREDENTIAL_VAULT_BACKEND=aws-kms` | PASSED na configuração e no boot |
| Contexto com `user_id`, `exchange`, `environment`, `credential_id` | PASSED |
| Fail-closed em produção | PASSED |
| Ownership isolado com RLS | PASSED (PostgreSQL real) |
| Testnet/Demo/Live isolados | PASSED |
| Live desabilitado por padrão | PASSED |
| Sem nova rota alternativa de execução | PASSED |
| RiskManager/AI voting preservados | PASSED |
| Sem fabricar resultados; SKIPPED ≠ PASSED | PASSED (relatórios separam categorias) |

---

## 6. Recomendação

Aprovar a B4 para revisão humana com as seguintes condições antes de produção:

1. ~~Executar os testes com credenciais reais (KMS + Binance testnet).~~
   Concluído em 2026-12-06 (7/7 PASSED); ver
   `ENGINEERING_B4_REAL_INTEGRATIONS.md`.
2. ~~Implantar rate limiting distribuído.~~ Concluído em 2026-12-08 com Redis e
   fallback local; monitorar `degraded` no health.
3. Configurar `AUTH_COOKIE_SECURE=true`, `AUTH_MODE=database`,
   `CREDENTIAL_VAULT_BACKEND=aws-kms`, `EXCHANGE_CREDENTIAL_SOURCE=vault` e
   domínio de cookie no ambiente de produção.
4. Manter live desligado por padrão; quando habilitado, exigir autorização
   aprovada, armadura explícita por credencial e revisão de risco (implementado
   e coberto por testes; nenhuma ordem real foi enviada).
