# B4 — Plano de implementação (auditoria inicial)

Data: 2026-12-04 · Base: `master` @ `649a763` · Sandbox `sandbox:root`

## 1. Inventário do estado encontrado

| Componente | Estado real | Lacuna para B4 |
| --- | --- | --- |
| Identidade | `api/dependencies.py` autentica usuários de `Settings` (`AUTH_MODE=env/demo`), JWT HS256 sem `sid`, sem usuário em banco | Não há usuário persistido, Argon2, sessão, refresh, revogação, reset, MFA |
| Senhas | comparação direta de segredo em `Settings` | sem hash; sem política de senha |
| Sessão | token stateless de 30 min | sem revogação, sem rotação, sem cookie, sem CSRF |
| Cofre | `EnvelopeVault` B3 com contexto `{provider, credential}` e tabela `credential_ciphertext_v1` | sem `user_id`, `exchange`, `environment`, `credential_id`; sem metadados de credencial |
| Credencial de exchange | resolução única por provider via `security/exchange_credentials.py` | sem dono, sem múltiplas contas, sem validação de conexão |
| Live | flags globais (`live_authorization.py`) | sem autorização por usuário, sem gate de propriedade/permissão |
| WebSocket | apenas `/ws/dashboard` (runtime) | sem foundation de exchange, heartbeat/reconexão |
| Core | `OrderManager`/`ExecutionEngine` sem identidade de execução | rota `/order` não vincula usuário a credencial |
| Banco | PostgreSQL 16.15 + Alembic head `d4b8f1c7a2e5` | sem tabelas de identidade/credencial/R authorization |

Baseline executado nesta sessão: **534 passed, 13 skipped** (11 Redis sem serviço, 2 AWS KMS sem credencial).

## 2. Decisões de arquitetura

1. **Multi-user dentro de single-tenant (B8 preservado).** O produto continua `TENANT_MODE=single`; vários usuários coexistem no mesmo tenant, mas cada um tem identidade e credenciais próprias. Nenhuma decisão de B8 é reaberta.
2. **B3 preservado.** `EnvelopeVault`, `AwsKmsClient` e `credential_ciphertext_v1` não são reescritos. A B4 adiciona um cofre *user-scoped* (`ScopedEnvelopeVault`) com contexto completo, reutilizando o mesmo `KmsClient` e a mesma resolução de região por ARN.
3. **Sessão server-side.** JWT curto (15 min) carrega `sid`; toda requisição valida sessão, versão de token e status do usuário no banco. Refresh opaco rotativo, hash SHA-256 em banco, cookie HttpOnly + CSRF double-submit.
4. **Argon2id** (`argon2-cffi==25.1.0`, m=64 MiB, t=3, p=4), parâmetros registrados no lock; falha fechada se o backend não estiver instalado.
5. **Credencial por usuário** com `credential_id` opaco (UUID), versão otimista, status explícito e ciphertext separado por campo (`api_key`/`api_secret`).
6. **Contexto de criptografia**: `{user_id, exchange, environment, credential_id, secret_type}`. O campo `secret_type` é adicionado além dos quatro exigidos para impedir troca entre key e secret.
7. **RLS PostgreSQL** em `exchange_credential_v1` e `exchange_credential_ciphertext_v1`, com `FORCE ROW LEVEL SECURITY` e `current_setting('app.user_id', true)`; a aplicação define `app.user_id` por transação. Autorização de backend continua sendo a primária.
8. **Live fechado por padrão**: autorização por usuário requer aprovação de admin; toggle de frontend só cria pedido `pending`; gate compõe flags globais, propriedade, endpoint, permissões e risco.
9. **Integração ao core sem novo caminho de ordem**: `OrderManager` recebe `ExecutionIdentity` resolvida no servidor; o engine por identidade é um `ExecutionEngine` com connector do usuário (mesma classe, mesmos gates).
10. **WebSocket**: foundation genérica + stream privado Binance (listenKey) atrás de `EXCHANGE_WS_ENABLED=false`; nenhum segredo vai ao browser.

## 3. Entregas por subfase

- **B4.1**: `security/passwords.py`, `security/totp.py`, `security/session_tokens.py`, `security/identity.py`, modelos `app_user_v1`/`auth_session_v1`/`auth_refresh_token_v1`/`auth_login_attempt_v1`/`auth_audit_event_v1`/`password_reset_v1`/`user_mfa_v1`/`user_secret_ciphertext_v1`.
- **B4.2**: `security/scoped_cipher.py`, `security/user_credential_vault.py`, `security/user_secret_store.py`, `exchange_credential_v1` + `exchange_credential_ciphertext_v1`, migração `b4f7c2e9a1d8`.
- **B4.3**: `security/exchange_credential_service.py` (CRUD, ownership, versão otimista, revogação), RLS.
- **B4.4**: `security/exchange_connection_manager.py` (validação assinada, endpoints por ambiente, status), rotas `/exchange-credentials`.
- **B4.5**: `execution/ws_foundation.py` + `execution/binance_stream.py` (listenKey, heartbeat, reconexão).
- **B4.6**: `execution/live_gate.py`, tabelas `live_authorization_v1`/`execution_control_v1`, rotas de admin e de pedido.
- **B4.7**: `core/execution_identity.py`, `ExchangeConnector.from_adapter`, `OrderManager`/`ExecutionEngine` com connector por identidade, rota `/order` vinculada à sessão.
- **B4.8**: testes reais por categoria, PostgreSQL/RLS, relatórios.

## 4. Dependências externas que podem bloquear homologação

- **AWS KMS real**: nenhuma credencial AWS presente no Sandbox nesta sessão (`~/.aws` ausente). Testes de KMS real ficam `SKIPPED`/`BLOCKED`; o restante do cofre é provado com `FakeKms` e store PostgreSQL real.
- **Binance Testnet real**: nenhuma chave presente no `.env`; validação de conexão é provada contra servidor HTTP local determinístico (assinatura/host/erro) e o teste real fica `BLOCKED`.
- **Docker**: ausente (bloqueio B5 herdado).
