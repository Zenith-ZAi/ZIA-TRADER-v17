# ENGINEERING_B19_4_TEST_EVIDENCE

Data: 2026-12-29 · Branch: `engineering/b19-4-core-integrity` · Commit validado em worktree limpa: `3958a1b3097bd21af6d0ae487bf209ee56cdb77f`

## 1. Resumo Consolidado das Execuções

| Validação | Comando / Alvo | Resultado Exato | Ambiente / Observações |
|---|---|---|---|
| Suíte completa (worktree limpa `ci_simulate.sh`) | `python -m pytest -q` (`TEST_DATABASE_URL=postgresql+psycopg2://...`) | **967 passed, 0 failed, 28 skipped** (174,21 s) | PostgreSQL 16 local; zero dependências não rastreadas |
| Suíte focada B19.4 | `python -m pytest -q tests/test_b194_*.py` | **12 passed, 0 failed, 0 skipped** (1,49 s) | Auth/Scope Bridge, Ledger Autoritativo, Adapter Read-Only, IA/Infra |
| Contrato de rotas e infra | `python -m pytest -q tests/test_application_factory.py tests/test_b18_infrastructure_security.py tests/test_b194_*.py` | **33 passed, 0 failed, 1 skipped** (9,76 s) | 1 skipped: `docker` CLI ausente no Sandbox (ativo no GitHub Actions CI) |
| Compilação estática | `python -W error::SyntaxWarning -m compileall -q -x '(^\|/)\.venv/' .` | **0 erros, 0 warnings** (`COMPILEALL_ZERO_WARNINGS_OK`) | 236 arquivos Python auditados |
| Migrations Alembic | `alembic heads && alembic upgrade head && alembic check` | **1 head (`d8a11c4e52f0`)**, upgrade limpo, `No new upgrade operations detected` | PostgreSQL 16 (`zia_test`) |
| Contrato Frontend ↔ FastAPI | `python3 scripts/ci/react_api_contract_check.py` | **CONTRACT_OK** (72 rotas HTTP + 1 WS; 20/20 caminhos React) | Incluindo `GET /ledger/status` |
| Build de produção React | `cd frontend && npm ci --no-audit --no-fund && npm run build` | **PASSED** (95 módulos, 186 ms, `dist/index.html` gerado, **0** arquivos `.map`) | Node v22.23.4, Vite 8.4.6 |
| Conectividade Testnet (read-only) | `BinanceSpotTestnetReadOnlyAdapter` → `https://testnet.binance.vision` | **READONLY_ADAPTER_LIVE_TESTNET_OK** (`balances=550, open_orders=0, trades=0, evidence_class=testnet`) | Somente leitura controlada; **0 ordens enviadas**; zero segredos em log |

## 2. Cobertura das Novas Suítes B19.4

1. `tests/test_b194_auth_scope_bridge.py`:
   - Rejeição fail-closed de `demo` e ausência de `tenant_id` (`AuthScopeBridgeError`).
   - Resolução autoritativa de `TrustedCaller` → `ClientScope` com papel `trader` e isolamento cross-tenant (`ScopeResolutionError`).
2. `tests/test_b194_authoritative_ledger.py`:
   - Produtor append-only (`record_balance_snapshot`, `record_fact` para fill/fee/funding/cashflow) com idempotência por `fact_id` e detecção de colisão de payload (`AuthoritativeLedgerConflictError`).
   - Reconciliação determinística (sem divergência vs divergência financeira explícita), preservação de todos os constraints `d8a11c4e52f0`, recuperação após restart (`recover_scope_state`), gate de risco (`evaluate_authoritative_ledger_gate`) e proibição estrita de mistura entre `simulated`, `backtest`, `testnet` e `production`.
   - Endpoint `GET /ledger/status` autenticado.
3. `tests/test_b194_binance_readonly_adapter.py`:
   - Rejeição fail-closed de URLs Mainnet (`api.binance.com`).
   - Parse determinístico de `/api/v3/account`, `/api/v3/openOrders` e `/api/v3/myTrades` via `httpx.MockTransport`.
   - Tratamento de `429 Retry-After` e retry limitado em `5xx` com mensagens de erro sanitizadas (sem vazamento de `api_key` ou `api_secret`).
4. `tests/test_b194_ai_and_infra_integrity.py`:
   - Pesos de votação de IA aprovados (`Transformer 0.30 / LSTM 0.30 / Ensemble 0.40`) e fallback `HOLD` fail-closed em NaN/Inf/baixa confiança/conflito.
   - Verificação de `docker-compose.vps.yml` (`AUTH_MODE: ${AUTH_MODE:-env}`, `LIVE_TRADING_ENABLED: "false"`), templates `.env.{staging,vps,production}.example` e allowlists Nginx (`ledger`, `passkey`, `market-data`).

## 3. Evidências e Integridade

- Manifesto SHA-256 versionado em `docs/evidence/b194/manifest.json`.
- Logs completos locais em `docs/evidence/b194/clean_worktree_ci.log` e `docs/evidence/b194/full_suite_b194.log` (não versionados por regra `*.log` do `.gitignore`).
