# ZIA-TRADER-v17

Bot de trading algorítmico (FastAPI + React). Backend em Python 3.12, IA (Transformer/LSTM/XGBoost/RandomForest), execução *paper* com broker virtual, Execution Gates, ledger de equity, multi-tenant com RLS e painel web. **Live trading está desligado em todas as configurações padrão.**

Estado atual: candidata de engenharia (B19.3, 2026-12-28). O Sandbox valida lógica, contratos e integração leve; a validação operacional (KMS real, Testnet contínua, soak, proxy público) pertence ao VPS. Classificação: **PRODUÇÃO NÃO ACEITA**.

## Arquitetura

| Camada | Módulos |
|---|---|
| API | `api/application.py`, `api/routers/*` (auth, identity, exchange_credentials, market, operations, engines, live_admin, health, passkeys) |
| Autenticação | `AUTH_MODE=env` (Sandbox) ou `database` (multi-tenant, RLS); JWT HS256 (`PyJWT`); TOTP (`/auth/mfa/*`); WebAuthn passkeys opcionais (`/passkey/*`, PR #35) |
| Cofre de credenciais | Produção: `security/credential_vault.py`, `envelope_vault.py`, `user_credential_vault.py` (AWS KMS envelope, tabela `credential_ciphertext_v1`). Lease tenant-scoped: `core/credential_vault.py` (PR #36) |
| Gateway de exchange | `execution/exchange_gateway.py` — privado, **read-only**, allowlist, flag desligada (PR #37) |
| Dados de mercado | Binance spot público; datasets certificados `data/raw/binance/spot/*.csv.gz` + manifesto SHA-256 em `data/manifests/` |
| IA / estratégias | `ai/`, `core/*` (regime, padrões, risco, sinais), modelos em `models/` (não versionados) |
| Execução | `execution/order_manager.py`, broker virtual/paper, Execution Gates (`execution/trading_gates.py`, `core/*gate*`), live gate `execution/live_gate.py` |
| Ledger | Equity ledger `equity_ledger_v1` (fonte de saldo/PnL) e fundação *schema-only* do ledger autoritativo `ledger_*_v1` (PR #38, sem produtor ainda) |
| Frontend | Painel legado `web/` em `/` e painel React 19 + Vite 8 em `frontend/` servido em `/app/` |
| Persistência | PostgreSQL 16 (produção/CI) ou SQLite (dev/testes); Alembic em `migrations/` |
| Observabilidade | `/metrics` (Prometheus), `/health`, `/healthz`, `/livez`, `/readyz` |

## Integração backend/frontend

O painel React usa a mesma origem: `POST /token` (form `username`/`password`) → `GET /users/me` → `GET /system/status` (a cada 15 s) e WebSocket `/ws/dashboard` (primeira mensagem `{"type":"auth","schema_version":"b14_ws_auth_v1","access_token":...}`; keepalive 20 s porque o servidor fecha conexões ociosas em 30 s). `scripts/ci/react_api_contract_check.py` falha o CI se o frontend chamar um caminho que não exista no FastAPI.

## Instalação (desenvolvimento)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
uv pip sync --torch-backend cpu requirements.lock   # runtime travado (hashes); dev: + requirements-dev.txt
cp .env.example .env                                   # sem segredos reais
alembic upgrade head
uvicorn api.application:app --reload                   # ou: python main.py
```

Testes:

```bash
pytest -q                                   # SQLite; integrações PostgreSQL/Testnet são puladas
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test pytest -q
cd frontend && npm ci && npm run build && python ../scripts/ci/react_api_contract_check.py
```

Marcadores: `local_model_artifacts` (testes que exigem `models/b12_candidates/`, não versionado), integrações opt-in por env (`TEST_DATABASE_URL`, `BINANCE_TESTNET_KEY/SECRET`, KMS).

## Docker e Sandbox

```bash
# Stack completo (api, worker, postgres, redis, frontend/nginx TLS)
docker compose --profile proxy up -d
# Sandbox em host-net (rede bridge bloqueada em alguns kernels)
docker compose -f docker-compose.yml -f docker-compose.sandbox-hostnet.yml --profile proxy up -d
# Parar SEM -v (preserva volumes)
docker compose ... down
```

Imagens configuráveis: `APP_IMAGE`, `FRONTEND_IMAGE` (rollback = apontar para a imagem anterior). `deploy/tls` deve ficar `root:root 0700`. Login do Sandbox (modo `env`): `sandbox` / `sandbox-local-only-not-for-staging`.

## Endpoints principais

| Grupo | Rotas |
|---|---|
| Auth | `POST /token`, `GET /users/me`, `POST /auth/login·logout·refresh·register`, `GET/DELETE /auth/sessions`, `POST /auth/mfa/enroll·verify·confirm·disable`, `POST /auth/password/*`, `GET/POST /auth/users` (admin) |
| Passkeys | `POST /passkey/registration/options·verify`, `POST /passkey/authentication/options·verify` |
| Status | `GET /system/status`, `/dashboard/status`, `/status`, `/health`, `/healthz`, `/livez`, `/readyz`, `/metrics` |
| Credenciais | `GET/POST /exchange-credentials`, `GET/PATCH/DELETE /exchange-credentials/{id}`, `PUT …/secret`, `POST …/validate` (Binance; 503 `database_auth_not_enabled` em modo `env`) |
| Mercado/IA | `GET /market`, `/market/candles`, `/market/candles/analysis`, `/market/candles/catalog`, `POST /market-data/collect`, `GET /core/analyze`, `POST /core/sync`, `GET /decisions`, `GET /models/preflight` |
| Execução | `POST /trading/start·stop`, `/order`, `/order/confirm`, `/order/cancel`, `/sniper/start`, `POST /runtime/reload` |
| Admin/live | `GET /admin/dashboard`, `POST /admin/kill-switch`, `/admin/live/*` (arm, request, approve, revoke, emergency) |
| WebSocket | `/ws/dashboard` |

## Configuração de segurança

- `LIVE_TRADING_ENABLED=false`, kill switch ativo; `BINANCE_MODE` live/mainnet recusado em staging/produção.
- Staging/produção exigem `AUTH_MODE=database`, `CREDENTIAL_VAULT_BACKEND=aws-kms`, `EXCHANGE_CREDENTIAL_SOURCE=vault`, Redis para rate limit (validado por `config/startup_validation.py`).
- Flags de novas features desligadas por padrão: `PASSKEY_MFA_REQUIRED`, `PASSKEY_ENROLLMENT_ENABLED`, `CREDENTIAL_VAULT_ENABLED` (lease vault), `EXCHANGE_GATEWAY_READ_ONLY_ENABLED` (recusada em produção até homologação).
- Segredos só via `.env` (chmod 600, gitignored); CI roda gitleaks escopado aos commits novos e recusa env files versionados.

## Implementado × pendente

| Implementado e testado no Sandbox | Pendente (VPS / decisão) |
|---|---|
| Backend B1–B19.1, datasets certificados, IA/estratégias, gates, ledger de equity, painel React | Staging controlado no VPS (ver `docs/B19_1_VPS_READINESS_CHECKLIST.md`) |
| WebAuthn passkeys (MFA opcional) | UI de passkey no painel; autenticador real |
| Cofre KMS com lease (PR #36) | KMS/IAM real; ligação do lease ao gateway |
| Gateway read-only fail-closed (PR #37) | Adapter Binance read-only real; homologação Testnet |
| Fundação do ledger autoritativo (PR #38) | Produtor, reconciliador e consumidor de risco |

Limitações de prontidão para VPS: modo `database` + RLS com tenants reais, KMS real, TLS público/proxy, soak/estabilidade, região Binance (HTTP 451 em alguns IPs), saque desativado na chave Mainnet, rotação das credenciais compartilhadas. **Nenhum teste de Sandbox aprova produção.**

## Estrutura

`api/` · `ai/` · `core/` · `execution/` · `security/` · `risk/` · `learning/` · `infra/` · `monitoring/` · `migrations/` · `tests/` · `frontend/` · `web/` · `deploy/` · `docs/` (relatórios por fase, evidências em `docs/evidence/`) · `.engineering/state/` (estado de execução).
