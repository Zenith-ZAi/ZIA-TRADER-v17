# B19.1 — Matriz de Integração do Core (Backend, IA, Execução, Infraestrutura)

Data: 2026-12-23 (AST) · HEAD `649a763bd8b4c92953850e6cc34e04c7e94fc566` · branch `master` · Ambiente: Sandbox (Compose host-net `zia-b19`), `BINANCE_MODE=simulated`, `LIVE_TRADING_ENABLED=false`, `LIVE_KILL_SWITCH=true`, `AUTONOMOUS/MANUAL_TRADING_ENABLED=false`, `NEURAL_MODELS_ENABLED=false`.

Evidências base desta matriz:

- Probe de runtime: `scripts/sandbox/b191_runtime_integration_probe.py` → `docs/evidence/b191/runtime_integration_probe.json` (instancia o `TradingManager` real e verifica cada componente/atributo).
- Fluxo de contrato via nginx TLS: `scripts/sandbox/b191_api_contract_flow.py` → `docs/evidence/b191/api_contract_flow.json`.
- Browser E2E (Chromium/Playwright): `scripts/sandbox/b191_browser_e2e.py` → `docs/evidence/b191/browser_acceptance.json`.
- Regressão completa: `docs/evidence/b191/full_suite_final.log` — **930 passed, 0 failed, 8 skipped, 1 deselected** (177 s). O número "referências por módulo" abaixo é a contagem de testes que citam o módulo no nome ou no corpo (grep), não uma cobertura de linhas.

Legenda de integração: **Runtime** = instanciado pelo `TradingManager`/API real (verificado pelo probe); **Lib/CLI** = biblioteca ou ferramenta usada por scripts/testes por design; **Entry** = ponto de entrada de processo.

---

## 1. Backend / API

| Módulo | Implementação | Integração | Evidência de teste | Limitações | Validação externa |
|---|---|---|---|---|---|
| `main.py` (FastAPI app) | Completa | Entry (uvicorn) | Smoke de imagem (CI), `/readyz` 200, 71 rotas, `test_api` (≥15 refs) | — | VPS: bind 127.0.0.1 atrás do nginx (já suportado por `API_HOST`) |
| `api/application.py` (factory) | Completa | Runtime | 15 refs; `test_application_factory`; probe 15/15 componentes | — | — |
| `api/routers/identity.py` (login/token/users/me) | Completa | Runtime | 18 refs; fluxo: 401 sem auth, 401 senha errada, 200 login form-encoded, `/users/me` 200, token inválido 401 | Modo `env`: JWT stateless, sem logout server-side (`/auth/logout` = 503 `database_auth_not_enabled`); expiração depende de `ACCESS_TOKEN_EXPIRE_MINUTES` | Modo `database` (revogação) validado só no VPS |
| `api/routers/engines.py` (dashboard, status, WS) | Completa | Runtime | 4 refs; `test_websocket_auth`, `test_b4_websocket`, `test_b7_frontend_api`, `test_b17_1` (65 passed / 1 skipped no foco) | **Corrigido em B19.1**: WS esperava frame antes do `accept()` → navegador ficava "Conectando…". Agora `accept()` primeiro, 1º frame com timeout de 10 s, falha → 1008; `?token=` segue recusado antes do accept | Soak WS atrás de proxy real no VPS |
| `api/routers/market.py` | Completa | Runtime | 54 refs; `/market`, `/market/candles/catalog` 200 via proxy | Dados do feed simulado no Sandbox | Binance pública real no VPS |
| `api/routers/operations.py` (logs, system/status) | Completa | Runtime | 4 refs; 200 via proxy | — | — |
| `api/routers/exchange_credentials.py` | Completa | Runtime | 4 refs; `security/user_credential_vault.py` 2, `security/exchange_credential_service.py` 6 | Cifragem local/KMS conforme configuração | Envelope KMS AWS real (bloqueador externo) |
| `api/routers/live_admin.py` | Completa | Runtime | Sem teste pelo nome; coberto por `test_b19_1_release_contract` (snapshot de segurança) e testes de live-gate/arm | Arm live exige autorização explícita | Mainnet: prova de withdrawal desabilitado (bloqueador externo) |
| `api/frontend.py` (serve SPA) | Completa | Runtime (container frontend/nginx) | 4 refs; `test_b16_frontend_history`; browser E2E | — | — |

## 2. Núcleo de IA e sinais

| Módulo | Implementação | Integração | Evidência de teste | Limitações | Validação externa |
|---|---|---|---|---|---|
| `learning/model_registry.py` | Completa | Runtime (`neural_models_ready=false`) | 9 refs; probe `production_eligible={}` | Artefatos atuais são sintéticos → `production_eligible=False`; **não promovidos** | Treino real só no VPS (requisito do usuário) |
| `ai/price_transformer_model.py` | Completa | Runtime (`transformer_model`) | 2 refs; `transformer.pt` 3.39 MB, versão rastreável | Modelo sintético | Treino real |
| `ai/price_lstm_model.py` | Completa | Runtime (`lstm_model`) | 1 ref; `lstm.pt` 8.19 MB | Modelo sintético | Treino real |
| `ai/ensemble_model.py` / `ai/calibrated_ensemble.py` | Completa | Runtime (`ensemble_model`) | 3 + 1 refs; `rf_model.joblib`, `xgb_model.joblib`, `ensemble_metadata.json` | Modelos sintéticos | Recalibração com dados reais |
| `ai/preflight.py` | Completa | Runtime | 9 refs; fail-closed (bloqueia sem artefato válido) | — | — |
| `ai/feature_pipeline.py` / `ai/refined_features.py` | Completa | Runtime (`feature_pipeline`) | 7 + 1 refs | — | Regime real de volatilidade |
| `ai/whale_detector.py` | Completa | Runtime | 2 refs | **Ajustado em B19.1**: `except: pass` → `logger.debug(exc_info=True)` | Dados on-chain reais |
| `data/news_processor.py` | Completa | Runtime | 12 refs | Feed noticioso depende de provedor | Provedor real no VPS |
| `core/market_signals.py` / `core/candle_analysis.py` (reconhecimento de padrões) | Completa | Runtime | 8 + 3 refs | — | Velas reais (feed real) |
| `core/feature_pipeline.py` (indicadores) | Completa | Runtime | 7 refs | — | — |
| `learning/neural_training.py`, `learning/b6_pipeline.py`, `learning/calibration.py`, `learning/ensemble_training.py`, `learning/dataset_provenance.py`, `learning/model_drift_scheduler.py` | Completa | Lib/CLI (offline) | 2 refs (neural_training) + pipelines B6/B13 | **Treinamento pesado deferido ao VPS**; cleanup silencioso em `b6_pipeline`/`training_pipeline` mantido (intencional, não afeta decisão) | Treino/deriva em produção |

## 3. Estratégia, decisão, risco e execução

| Módulo | Implementação | Integração | Evidência de teste | Limitações | Validação externa |
|---|---|---|---|---|---|
| `core/engine.py` (strategy + decision engine) | Completa | Runtime | 49 refs; probe 18/18 atributos (`pre_market_gate`, `regime_detector`, `trend_alignment_filter`, `pattern_memory`, `event_guard`) | — | Regimes de mercado reais |
| `core/model_voting.py`, `core/decision_snapshot.py`, `core/decision_trace.py` | Completa | Runtime | 6 + 6 + 2 refs | Voting/gates preservados | — |
| `core/strategy_validation.py` | Completa | Runtime | 2 refs | — | — |
| `core/integration_pipeline.py` (B17.4 closed-bar) | Completa | **Lib (não-runtime)** — helper de referência usado por `test_b17_4` | 1 ref | Caminho produtivo equivalente está em `engine.py`; documentado como helper de teste | — |
| `risk/risk_ai.py` | Completa | Runtime (`risk_ai`) | 8 refs | Fail-closed (73 dos 86 handlers silenciosos são `return None` intencionais) | — |
| `execution/trading_gates.py` | Completa | Runtime | 4 refs | 12 gates no snapshot do WS | — |
| `execution/order_manager.py` | Completa | Runtime (`order_manager`) | 10 refs | — | — |
| `execution/execution_engine.py` + `execution/cost_aware_executor` | Completa | Runtime (`cost_aware_executor`) | 11 refs | — | — |
| Broker virtual `execution/simulated_execution.py` | Completa | **Lib (replay B13/B14)**; runtime usa `exchange_connector` em modo simulado | 2 refs | Ordem manual → `{"status":"rejected","reason":"negociação manual desabilitada"}` (verificado via proxy e UI) | — |
| Ledger: `execution/reconciliation.py`, migração `b5a1c3e5f7d9_position_ledger_v1`, `a5c74e8d2b91_equity_ledger_v1_audit_only` | Completa | Runtime | 14 refs (reconciliation); integridade do ledger validada | Equity ledger é audit-only (decisão B14) | Conciliação com exchange real |
| `execution/exchange_connector.py`, `execution/market_connector.py` (adapters) | Completa | Runtime (`exchange_connector` é também `market_connector`) | 16 + 8 refs; Testnet read-only: `/api/v3/account` 200, saldo fictício | — | Mainnet/Testnet em produção (bloqueadores externos) |
| `execution/live_gate.py`, `execution/live_authorization.py` (arm live) | Completa | Runtime | 4 + 6 refs; migração `b4d2e4f6a8c0` | LIVE desabilitado | Mainnet permission proof |
| `execution/oco_manager.py` | Completa | Runtime | coberto por order_manager/reconciliation | Detecção do broker simulado por nome de classe | — |
| `execution/user_data_stream.py` | Completa | **Lib** (opt-in) | 1 ref (skip sem `BINANCE_TESTNET_KEY/SECRET`) | Bloqueado externamente (sem credenciais no env do Sandbox) | Testnet stream no VPS |
| `core/client_scope.py`, `core/execution_identity.py`, `security/identity.py` | Completa | Runtime (isolamento multi-tenant) | 3 + 3 + 18 refs; `test_postgres_client_scope`, `test_tenant_isolation_api` | — | Isolamento multi-usuário real no VPS |

## 4. Persistência, infraestrutura e observabilidade

| Módulo | Implementação | Integração | Evidência de teste | Limitações | Validação externa |
|---|---|---|---|---|---|
| `database.py` (SQLAlchemy, Alembic head `b16f4a9c8e21`, 55 tabelas) | Completa | Runtime (PostgreSQL 17 no Compose) | 64 refs; backup/restore isolado no CI; `REQUIRE_ALEMBIC_HEAD=true` | — | PostgreSQL gerenciado no VPS |
| `database_manager.py` | Completa | Runtime | 43 refs | — | — |
| `infra/redis_cache.py` | Completa | Runtime (Redis com AOF, capabilities ajustadas em B19) | 16 refs; fail-closed sem Redis (provado em B19) | — | Redis gerenciado no VPS |
| `worker.py` | Completa | Runtime (container `worker`) | 6 refs; recuperação após restart em lote (B19.1) | — | Soak contínuo no VPS |
| WebSockets (`/ws/dashboard`) | Completa | Runtime | Browser E2E: "WebSocket conectado"; `test_b19_1_release_contract` | Polling fallback no frontend se WS falhar | Proxy real (WS upgrade) no VPS |
| `monitoring/metrics.py`, `monitoring/structured_logging.py`, `monitoring/telemetry/*`, `deploy/prometheus.yml`, `alert_rules.yml` | Completa | Runtime | Cobertura indireta; `/logs`, `/system/status` 200 | — | Prometheus/Grafana reais no VPS |
| `config/settings.py`, `config/startup_validation.py` | Completa | Runtime (lê env no import) | `test_b19_1_release_contract` (API_HOST, restart policies) | — | — |
| `admin_console.py` | Completa | CLI | — | Ferramenta operacional | — |
| Compose (`docker-compose.yml`, `docker-compose.vps.yml`, `docker-compose.sandbox-hostnet.yml`), nginx (4 confs), Dockerfiles | Completa | Infra | `docker compose config` no CI; restart policies (6 serviços) validados em restart em lote: ready via proxy em 21 s, `RestartCount=0` | Sandbox usa host-net; bridge/portas/TLS público deferidos | Bridge, firewall, TLS público, soak |

---

## 5. Achados e correções B19.1

1. **WS do dashboard travado para navegadores** (`api/routers/engines.py`) — defeito crítico de contrato frontend/backend; corrigido com `accept()` antes da espera do 1º frame, limitado a 10 s, fechamento 1008 em falha de auth; nenhum dado trafega antes da autenticação. Coberto por 4 testes novos em `tests/test_b19_1_release_contract.py`.
2. **Restart policy ausente no Compose de Sandbox** (`docker-compose.yml`) — após restart simultâneo o api/worker podiam ficar parados (uvicorn `STARTUP_FAILURE=3` enquanto o PostgreSQL subia). `restart: unless-stopped` adicionado a db, redis, api, worker, frontend e nginx; `restart: "no"` ao job db-init (VPS já tinha).
3. **Handler silencioso** em `ai/whale_detector.py` — `pass` → `logger.debug(exc_info=True)`.

## 6. Módulos desconectados / placeholders

O grafo de importação (`/tmp/import_graph.py` → 237 módulos de produção) mostrou 83 módulos sem importador de produção; quase todos são **pontos de entrada** (scripts de deploy, homologação, analytics, research, sandbox) ou **bibliotecas usadas por design em testes/CLI**: `core/client_scope.py` (multi-tenant, exercitado via API/testes), `core/integration_pipeline.py`, `execution/simulated_execution.py`, `execution/user_data_stream.py`, `learning/model_drift_scheduler.py`, `admin_console.py`. **Nenhum placeholder de decisão** foi encontrado nos caminhos críticos: todos os componentes de IA, risco, gates, ordem, ledger, DB e Redis estão instanciados no runtime (probe 15/15 e 18/18).

Handlers silenciosos: 86 ocorrências — 73 `return None` (fail-closed de gates/risco, intencionais), 11 `pass` (métricas, fechamento WS, logging — não bloqueantes), 2 `continue`. Revisão concluída; nenhum mascara falha de execução.
