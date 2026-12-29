# ZIA-TRADER-v17

Bot de trading algorítmico (FastAPI + React). Backend em Python 3.12, IA (Transformer/LSTM/XGBoost/RandomForest), execução *paper* com broker virtual, Execution Gates G1–G12, ledger financeiro autoritativo append-only, cofre KMS, gateway read-only de exchange, multi-tenant com RLS e painel web. **Live trading está desligado em todas as configurações padrão.**

Estado atual: candidata de engenharia consolidada (**B19.4**, 2026-12-29). O Sandbox valida lógica, contratos, reconciliação determinística e conectividade read-only controlada na Binance Spot Testnet; treino pesado de IA, volatilidade real, soak de 72h+, KMS/IAM real e TLS público pertencem à VPS dedicada. Classificação: **PRODUÇÃO NÃO ACEITA (READY FOR CONTROLLED VPS STAGING)**.

## Arquitetura

| Camada | Módulos | Status B19.4 |
|---|---|---|
| API | `api/application.py`, `api/routers/*` (auth, identity, exchange_credentials, market, operations, engines, live_admin, health, passkeys) | IMPLEMENTED · INTEGRATED |
| Autenticação & Escopo | `AUTH_MODE=env` (Sandbox/bootstrap) ou `database` (multi-tenant/RLS); JWT HS256; TOTP (`/auth/mfa/*`); WebAuthn (`/passkey/*`); ponte fail-closed `core/auth_scope_bridge.py` → `core/client_scope.py` | IMPLEMENTED · LOGICALLY VALIDATED |
| Cofre de credenciais | Canônico produção: `security/credential_vault.py`, `envelope_vault.py`, `user_credential_vault.py` (`credential_ciphertext_v1`). Lease tenant-scoped: `core/credential_vault.py` (`credential_vault_v1`) | IMPLEMENTED · LOGICALLY VALIDATED (KMS real: PENDING VPS) |
| Gateway de exchange | `execution/exchange_gateway.py` + `execution/binance_readonly_adapter.py` (somente leitura, allowlist `testnet.binance.vision`, backoff 429/5xx, flag desligada por padrão) | IMPLEMENTED · EXTERNALLY VALIDATED (read-only Testnet) |
| Dados de mercado | Binance Spot público; datasets certificados `data/raw/binance/spot/*.csv.gz` + manifesto SHA-256 em `data/manifests/` | IMPLEMENTED · LOGICALLY VALIDATED |
| IA / estratégias | `ai/`, `core/model_voting.py` (pesos aprovados: Transformer `0.30`, LSTM `0.30`, Ensemble `0.40`; HOLD fail-closed), `ai/preflight.py` | IMPLEMENTED · LOGICALLY VALIDATED (treino real: PENDING VPS) |
| Execução & Risco | `execution/order_manager.py`, broker virtual/paper, Execution Gates G1–G12 (`execution/trading_gates.py`), `risk/risk_ai.py`, `execution/live_gate.py` | IMPLEMENTED · LOGICALLY VALIDATED |
| Ledger Financeiro | Equity ledger (`equity_ledger_v1`), position ledger (`position_ledger_v1`) e motor autoritativo append-only `core/authoritative_ledger.py` sobre `ledger_*_v1` (revisão `d8a11c4e52f0`) com isolamento estrito `simulated/backtest/testnet/production` e `GET /ledger/status` | IMPLEMENTED · INTEGRATED · LOGICALLY VALIDATED |
| Frontend | Painel legado `web/` em `/` e painel React 19 + Vite 8 em `frontend/` servido em `/app/` (Status/Portfólio, Mercado/Decisões IA, Ledger/Reconciliação, Credenciais, Sessões/MFA/Passkeys, Saúde/Emergência) | IMPLEMENTED · INTEGRATED · LOGICALLY VALIDATED |
| Persistência & Infra | PostgreSQL 16, Redis 7, Alembic cabeça única `d8a11c4e52f0`, `docker-compose.yml`, `docker-compose.vps.yml` (`AUTH_MODE=${AUTH_MODE:-env}`), Nginx TLS (`deploy/*nginx*.conf`) | IMPLEMENTED · LOGICALLY VALIDATED (VPS deploy: PENDING) |
| Observabilidade | `/metrics` (Prometheus), `/health`, `/healthz`, `/livez`, `/readyz` | IMPLEMENTED |

## Integração backend/frontend

O painel React usa a mesma origem (`frontend/src/`): `POST /token` → `GET /users/me` → `GET /system/status` (polling 15 s) e WebSocket `/ws/dashboard` (1º frame JSON `{"type":"auth","schema_version":"b14_ws_auth_v1","access_token":...}`, nunca na URL, keepalive 20 s). Segredos nunca são exibidos nem persistidos em `localStorage`. O script `scripts/ci/react_api_contract_check.py` valida no CI todos os 20 caminhos de API usados pelo painel contra as 72 rotas HTTP + 1 WS do FastAPI.

## Instalação e testes (Sandbox)

```bash
bash scripts/sandbox/setup_environment.sh          # cria .venv, uv pip sync (CPU) e sobe PostgreSQL 16 local
source .venv/bin/activate
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"

# Migrations (cabeça única d8a11c4e52f0)
alembic heads && alembic upgrade head && alembic check

# Suíte de testes
python -m pytest -q
python -m pytest -q tests/test_b194_*.py

# Frontend (build produção + contrato React/FastAPI)
cd frontend && npm ci --no-audit --no-fund && npm run build && cd ..
python3 scripts/ci/react_api_contract_check.py
```

## Configuração de Testnet e Segurança

- Credenciais de Testnet ficam exclusivamente em `.env` local com `chmod 600` (listado em `.gitignore`, nunca versionado).
- `LIVE_TRADING_ENABLED=false`, `LIVE_MODE=false`, `LIVE_KILL_SWITCH=true`, `SHADOW_MODE_ENABLED=true`.
- `docker-compose.vps.yml` e os templates `.env.staging.example`, `.env.vps.example` e `.env.production.example` suportam `AUTH_MODE=database` (com `AUTH_COOKIE_SECURE=true`, `CREDENTIAL_VAULT_BACKEND=aws-kms` e `EXCHANGE_CREDENTIAL_SOURCE=vault`), preservando compatibilidade com `AUTH_MODE=env` para bootstrap inicial.
- Flags sensíveis permanecem `false` por padrão: `PASSKEY_MFA_REQUIRED`, `PASSKEY_ENROLLMENT_ENABLED`, `CREDENTIAL_VAULT_ENABLED`, `EXCHANGE_GATEWAY_READ_ONLY_ENABLED`.

## Endpoints principais

| Grupo | Rotas |
|---|---|
| Auth | `POST /token`, `GET /users/me`, `POST /auth/login·logout·refresh·register`, `GET/DELETE /auth/sessions`, `POST /auth/mfa/enroll·verify·confirm·disable`, `POST /auth/password/*`, `GET/POST /auth/users` |
| Passkeys | `POST /passkey/registration/options·verify`, `POST /passkey/authentication/options·verify` |
| Status & Ledger | `GET /system/status`, `/dashboard/status`, `/status`, `/ledger/status`, `/health`, `/healthz`, `/livez`, `/readyz`, `/metrics` |
| Credenciais | `GET/POST /exchange-credentials`, `GET/PATCH/DELETE /exchange-credentials/{id}`, `PUT …/secret`, `POST …/validate` |
| Mercado & IA | `GET /market`, `/market/candles`, `/market/candles/analysis`, `/market/candles/catalog`, `POST /market-data/collect`, `GET /core/analyze`, `POST /core/sync`, `GET /decisions`, `GET /models/preflight` |
| Execução | `POST /trading/start·stop`, `/order`, `/order/confirm`, `/order/cancel`, `/sniper/start`, `POST /runtime/reload` |
| Admin / Emergência | `GET /admin/dashboard`, `POST /admin/kill-switch`, `/admin/live/*` |
| WebSocket | `/ws/dashboard` |

## Diagramas e Relatórios B19.4

- Diagramas de arquitetura (12 diagramas): `docs/B19_4_ARCHITECTURE_DIAGRAMS.md`
- Relatório principal: `docs/ENGINEERING_B19_4_CORE_INTEGRITY_REPORT.md`
- Inventário de auditoria: `docs/ENGINEERING_B19_4_IMPLEMENTATION_INVENTORY.md`
- Evidências de testes: `docs/ENGINEERING_B19_4_TEST_EVIDENCE.md`
- Sincronização de repositório e PRs: `docs/ENGINEERING_B19_4_REPOSITORY_SYNC.md`
- Prontidão VPS: `docs/ENGINEERING_B19_4_VPS_READINESS.md`

## Rollback

- Código: `git revert -m 1 <merge-sha>` ou retorno à tag `v17.0.0-b19.1-rc1` (`c47173b`) / baseline B19.3 (`ea0ebf3`).
- Imagens Docker: selecionar digest anterior via `APP_IMAGE` e `FRONTEND_IMAGE` sem usar `docker compose down -v`.
- Banco de dados: migrations append-only bloqueiam downgrade quando há evidência gravada; restaurar via `pg_restore` do backup pré-deploy.
