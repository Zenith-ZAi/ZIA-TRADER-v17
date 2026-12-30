# ENGINEERING_B19_4_IMPLEMENTATION_INVENTORY

Data: 2026-12-29 · Branch: `engineering/b19-4-core-integrity` · Baseline: `ea0ebf3f9138c4bbb0fe7dc109cef80dff27a65a` (B19.3)

## 1. Resumo da Auditoria Estática (Fase A)

- Arquivos Python auditados: **236** (`api/`, `ai/`, `core/`, `execution/`, `security/`, `risk/`, `learning/`, `monitoring/`, `migrations/`, `scripts/`, raiz).
- Erros de sintaxe: **0**.
- `TODO` / `FIXME` / `XXX` / `HACK`: **0**.
- Funções com apenas `NotImplementedError` ou `pass`: **0**.
- `SyntaxWarning` identificado e corrigido: **1** (`scripts/sandbox/b191_frontend_contract_check.py:63`).
- Blocos `except ...: pass`: **24** triados — 11 em scripts de smoke/homologação (esperados para asserções negativas) e 13 em cleanup/degradação controlada (ex.: `exchange_gateway.py:220` cleanup de adapter; `distributed_rate_limiter.py:165` fallback local).

## 2. Inventário de Achados e Correções B19.4

| ID | Arquivo | Módulo | Causa-Raiz | Severidade | Dependências | Correção Aplicada | Estratégia de Validação | Status |
|---|---|---|---|---|---|---|---|---|
| INV-01 | `core/authoritative_ledger.py` | Core / Ledger | Fundação `d8a11c4e52f0` era *schema-only* sem produtor, consumidor ou reconciliador | **P1** | `database.py`, `d8a11c4e52f0` | Implementado `AuthoritativeLedgerService`, `assert_no_mixed_evidence_classes` e `evaluate_authoritative_ledger_gate` | `tests/test_b194_authoritative_ledger.py` (idempotência, reconciliação, restart, isolamento) | **IMPLEMENTED · LOGICALLY VALIDATED** |
| INV-02 | `execution/binance_readonly_adapter.py` | Execution / Gateway | `ExchangeGateway` não possuía adapter concreto para Binance Spot Testnet | **P1** | `execution/exchange_gateway.py`, `core/credential_vault.py`, `httpx` | Implementado `BinanceSpotTestnetReadOnlyAdapter` estritamente read-only com allowlist `testnet.binance.vision`, backoff 429/5xx e redação de segredos | `tests/test_b194_binance_readonly_adapter.py` + probe controlado na Testnet real | **IMPLEMENTED · EXTERNALLY VALIDATED (read-only)** |
| INV-03 | `core/auth_scope_bridge.py` | Core / Auth | Faltava ponte canônica entre identidade autenticada (`AuthenticatedUser`/JWT) e `TrustedCaller` / `resolve_client_scope` | **P1** | `core/client_scope.py`, `api/dependencies.py` | Implementado `caller_from_verified_identity` e `resolve_verified_account_scope` (fail-closed contra `demo` e cross-tenant) | `tests/test_b194_auth_scope_bridge.py` | **IMPLEMENTED · LOGICALLY VALIDATED** |
| INV-04 | `docker-compose.vps.yml`, `.env.*.example` | Infra / Auth | Discrepância `AUTH_MODE: env` fixo no `docker-compose.vps.yml` impedindo `AUTH_MODE=database` em staging/VPS | **P1** | `config/startup_validation.py` | Alterado para `AUTH_MODE: ${AUTH_MODE:-env}` + flags de cookies seguros, passkeys e vault nos templates `.env.*.example` | `tests/test_b194_ai_and_infra_integrity.py` + validação `startup_validation` | **IMPLEMENTED · LOGICALLY VALIDATED** |
| INV-05 | `api/routers/operations.py`, `deploy/*nginx*.conf` | API / Proxy | Ausência de endpoint `/ledger/status` e dessincronização da allowlist `deploy/nginx.conf` (`passkey`, `market-data`, `ledger`) | **P2** | `api/runtime_services.py`, `deploy/` | Adicionado `GET /ledger/status` e sincronizadas as 4 allowlists Nginx | `scripts/ci/react_api_contract_check.py` + suíte completa | **IMPLEMENTED · INTEGRATED** |
| INV-06 | `api/runtime_services.py` | API | `monitor_endpoint` apontava para `/execution/status` (rota inexistente) | **P2** | `api/routers/operations.py` | Corrigido para `/system/status` | Suíte completa de regressão | **IMPLEMENTED · LOGICALLY VALIDATED** |
| INV-07 | `frontend/src/components/OperationsPanels.jsx`, `Sidebar.jsx`, `Dashboard.jsx` | Frontend | Painel React cobria apenas status básico e credenciais; faltavam painéis de Mercado/Decisões, Ledger, Sessões/MFA/Passkeys e Emergência | **P2** | `api/routers/*` | Implementado `OperationsPanels.jsx`, navegação completa no `Sidebar.jsx` e badge `SIMULATED/TESTNET/LIVE` | `npm ci && npm run build` + `react_api_contract_check.py` (20/20 rotas OK) | **IMPLEMENTED · INTEGRATED** |
| INV-08 | `scripts/sandbox/b191_frontend_contract_check.py` | Scripts | Escape inválido `\)'` gerando `SyntaxWarning` em Python 3.12 | **P3** | — | String raw `r"([^)]*)\)"` | `python -m compileall -q .` sem warnings | **IMPLEMENTED · LOGICALLY VALIDATED** |

## 3. Análise de Código Duplicado e Arquitetura Canônica (Fase B)

| Responsabilidade | Implementações Existentes | Decisão Canônica B19.4 |
|---|---|---|
| Cofre de credenciais | `security/credential_vault.py` + `envelope_vault.py` + `user_credential_vault.py` (B3/B4) vs `core/credential_vault.py` (lease tenant-scoped PR #36) | Preservados sem destruição de callers: `security/*` é o cofre canônico da API de usuários (`/exchange-credentials`); `core/credential_vault.py` é o cofre de lease curto consumido exclusivamente por `ExchangeGateway` via `core/auth_scope_bridge.py`. |
| Feature engineering | `ai/feature_pipeline.py` (inferência/treino) vs `core/feature_pipeline.py` (runtime/replay causal) | Mantidos separados por responsabilidade (treino offline vs causal runtime); sem remoção destrutiva. |
| Ledger | `equity_ledger_v1` (audit-only), `position_ledger_v1` (runtime fills/PnL), `ledger_*_v1` (authoritative append-only) | `core/authoritative_ledger.py` consolidado como motor canônico de reconciliação append-only sobre `ledger_*_v1`, sem quebrar consumidores de `equity_ledger_v1` e `position_ledger_v1`. |
