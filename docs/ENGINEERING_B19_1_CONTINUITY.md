# B19.1 — Continuidade (prompt /home/ubuntu/upload/B19-Upgrade.txt: FINAL BACKEND CLOSURE & RELEASE CONSOLIDATION)

Início 2026-12-23 14:19 AST. Entregáveis exigidos: B19_1_FINAL_BACKEND_CLOSURE_REPORT.md, B19_1_CORE_INTEGRATION_MATRIX.md, B19_1_FRONTEND_BACKEND_VALIDATION.md, B19_1_GITHUB_SYNC_REPORT.md, B19_1_RELEASE_CANDIDATE_MANIFEST.md, B19_1_VPS_READINESS_CHECKLIST.md. Classificação final (READY FOR CONTROLLED VPS STAGING / PARTIALLY READY / BLOCKED). Não push/merge/tag/deploy; não iniciar B20; pedir autorização.

## Repo
HEAD 649a763bd8b4c92953850e6cc34e04c7e94fc566 = origin/master (git ls-remote OK). Branch master. Working tree: 68 modified, 290 untracked (290 entries por arquivo). `git add -A -n` → 369 arquivos, 7.4 MB. `*.log` gitignored (evidências .log não entram; JSON entra). models/ (389 MB) e deploy/tls, deploy/secrets gitignored.

## Segurança
gitleaks 8.30.1 (arm64, checksum OK, /tmp/gl/gitleaks): dir scan 25 hits, todos falsos positivos (key-1234567890 em scripts/sandbox/b4_smoke.py, testes, .pyc, SHA-256 de doc). Histórico completo: 15 hits, todos em commits 2025–2026-11-19 antigos (ROBO trader legado, .env.example API_PASSWORD=, dummy-key) — nenhum em B4–B19. .engineering/import_*.py sem segredos. Testnet: /api/v3/account canTrade=true canWithdraw=true (Spot Testnet, saldo fictício); apiRestrictions 404 na Testnet.

## Integração (probe scripts/sandbox/b191_runtime_integration_probe.py → docs/evidence/b191/runtime_integration_probe.json)
15/15 componentes do manager presentes; 18/18 atributos do engine presentes (transformer_model, lstm_model, ensemble_model, feature_pipeline, risk_ai, order_manager, db_manager, neural_models_ready=false, pre_market_gate, regime_detector, trend_alignment_filter, pattern_memory, event_guard, cost_aware_executor, data_feed). exchange_connector is market_connector=True (intencional). readyz 200, 71 rotas.
Import graph (/tmp/import_graph.py → /tmp/import_graph.json): 237 módulos prod; 83 sem importador prod, mas são scripts/entry points + módulos usados só em testes: core/client_scope.py (multi-tenant, test_client_scope/test_postgres_client_scope/test_tenant_isolation_api), core/integration_pipeline.py (usado no B17.4 teste + possível produção?), execution/simulated_execution.py (test b13/b14), execution/user_data_stream.py (test_b4_user_data_stream, opt-in), learning/model_drift_scheduler.py (script), admin_console.py (CLI). Verificar se integration_pipeline/simulated_execution deveriam estar no runtime (provável: broker virtual usado via make_harness/testes; engine usa ExecutionEngine simulado).
Silent handlers: 86 (73 return None fail-closed, 11 pass, 2 continue) — revisados, intencionais; whale_detector.py pass → logger.debug (alterado).

## Frontend/backend
scripts/sandbox/b191_frontend_contract_check.py → docs/evidence/b191/frontend_contract.json: 13 caminhos do app.js, 12 rotas API (ws/dashboard é WS, coberto por location /ws/). Todos cobertos por allowlist nginx e frontend-nginx.
scripts/sandbox/b191_api_contract_flow.py → docs/evidence/b191/api_contract_flow.json: status 401 sem login; /token form-encoded 401 senha errada, 200 ok; /users/me 200 (username sandbox, roles); token inválido 401; /system/status, /logs, /market, /market/candles/catalog 200; POST /order com MANUAL_TRADING_ENABLED=false → 200 {"status":"rejected","reason":"negociação manual desabilitada"} (fail-closed); WS sem token → 403/close 1008 ~10s; WS com token 101; logout: frontend não chama /auth/logout em env mode (JWT stateless; /auth/logout 503 database_auth_not_enabled — só database mode).
scripts/sandbox/b191_browser_e2e.py → docs/evidence/b191/browser_acceptance.json (+ b191_dashboard.png): PASSED via https://localhost:18443 (nginx TLS): título, login errado→erro, login ok, user label sandbox·env, WS "WebSocket conectado", safety "LIVE=false · KILL=true · AUTONOMIA=false · NEURAL=false · PRODUÇÃO=NÃO", market BTCUSDT simulado, order rejeitada, logout→login "Sessão encerrada.", 0 JS errors, 0 5xx. CSP script-src 'self' proíbe eval (usar polling python).

## Defeitos corrigidos B19.1
1. WS handshake: navegadores só enviam 1º frame após 101; servidor esperava frame antes do accept → deadlock; dashboard caía em polling. Fix api/routers/engines.py: accept() antes do wait (10s) no caminho first-frame; ?token= continua recusado antes do accept; falha → close 1008. Teste tests/test_b19_1_release_contract.py.
2. Sandbox docker-compose.yml sem restart policy → restart em lote deixava api/worker parados (uvicorn STARTUP_FAILURE=3 quando PG ainda subindo). Adicionado restart: unless-stopped em db/redis/api/worker/frontend/nginx e "no" em db-init. Testado: restart em lote → ready via proxy em 21s, RestartCount=0.
3. ai/whale_detector.py: pass → logger.debug(exc_info=True).
Imagem backend nova: sha256:6c47a75c624b23f1272f0d9e20231e8319f17e6d36426eed25d21ae4eaf50e1f (tag zia-trader:b18-sandbox).

## Testes
tests/test_b19_1_release_contract.py 5 passed (restart policies sandbox+vps, frontend endpoints cobertos por nginx, WS browser first-frame auth ok/bad 1008/?token reject, status snapshot safety, API_HOST). Foco WS/API/factory 65 passed 1 skipped. Teste PostgreSQL isolado (test_real_postgresql_pagination...) 1 passed. Regressão completa rodando em background (job_CI0Wpv7J → docs/evidence/b191/full_suite_final.log). B19 baseline: 925 passed, 8 skipped (5 b4_real_integrations testnet/kms, 1 b4_user_data_stream, 2 aws_kms — falta env BINANCE_TESTNET_KEY/ZIA_AWS_KMS_KEY_ID), 1 deselected (PostgreSQL, rodado separado).
Testes por módulo: grep já feito (ver /home/ubuntu/terminal_full_output/2026-12-23_18-34-27_978670_900306.txt).

## Modelos
docs/evidence/b191/model_artifact_manifest.json: 21 arquivos, 407 MB, models/ gitignored. transformer.pt/lstm.pt production_eligible=false (sintéticos), ensemble_metadata.json, rf/xgb joblib.

## CI
.github/workflows/ci.yml: gitleaks, env files untracked, uv pip sync lock, pip check, compileall, compose config, pytest, pip-audit runtime+dev, build backend+frontend, image hardening contract, smoke imports, scan packages.

## Stack
zia-b19 rodando em host-net (projeto DOCKER_COMPOSE_PROJECT_NAME=zia-b19). Parar no final: `DOCKER_COMPOSE_PROJECT_NAME=zia-b19 docker compose -f docker-compose.yml -f docker-compose.sandbox-hostnet.yml --profile proxy down` (sem -v). Build local: `sudo docker build --network=host -t zia-trader:b18-sandbox .`.

## FECHAMENTO (14:38 AST)
Regressão: 930 passed / 8 skipped / 1 deselected. 6 entregáveis escritos em docs/B19_1_*.md. Proposta de commit final: 377 arquivos. Tracker/state atualizados. Stack parado sem -v. Classificação: READY FOR CONTROLLED VPS STAGING. Aguardando autorização para push e staging; B20 não iniciada.
- 14:41 AST — commit 038a117 + tag v17.0.0-b19.1-rc1 enviados ao GitHub com autorização do usuário; gitleaks no commit: 22 achados, todos placeholders de teste/hashes.
