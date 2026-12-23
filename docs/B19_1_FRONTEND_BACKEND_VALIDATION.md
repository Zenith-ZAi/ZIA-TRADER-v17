# B19.1 — Validação de Contrato Frontend / Backend

Data: 2026-12-23 (AST) · Frontend existente (`web/` + container `frontend`), **sem redesenho** · Acesso testado: `https://localhost:18443` (nginx TLS → frontend / API).

Métodos (nenhuma conclusão baseada só em HTTP 200):

1. **Contrato estático**: `scripts/sandbox/b191_frontend_contract_check.py` → `docs/evidence/b191/frontend_contract.json` — extrai os caminhos chamados por `web/app.js` e cruza com as rotas FastAPI registradas e com as allowlists dos 4 arquivos nginx.
2. **Fluxo de API via proxy**: `scripts/sandbox/b191_api_contract_flow.py` → `docs/evidence/b191/api_contract_flow.json` — checa status, corpo JSON, forma do payload e comportamento de recusa.
3. **Browser E2E real**: `scripts/sandbox/b191_browser_e2e.py` → `docs/evidence/b191/browser_acceptance.json`, `browser_e2e.log`, `b191_dashboard.png` — Chromium 156 (Playwright) com login real, interações e captura de console/HTTP.

Resultado do contrato estático: **13 caminhos** usados pelo frontend; **12 casam** com rotas da API; `/ws/dashboard` é rota WebSocket coberta por `location /ws/` explícito. Todos os caminhos estão na allowlist dos 4 arquivos nginx (main, frontend, sandbox-hostnet, frontend-nginx.sandbox-hostnet).

| Área | Como foi validado | Resultado | Limitação / pendência |
|---|---|---|---|
| Login | Browser: senha errada → mensagem de erro; senha correta → dashboard; API: `/token` form-urlencoded 401/200 | OK | — |
| Logout | Browser: logout → tela de login com "Sessão encerrada."; token descartado no cliente | OK no modo `env` | Frontend não chama `/auth/logout`; no modo `env` o JWT é stateless (`/auth/logout` = 503 `database_auth_not_enabled`). Revogação server-side só no modo `database` (VPS) |
| Autenticação e expiração | 401 sem token; 401 com token inválido; expiração via `ACCESS_TOKEN_EXPIRE_MINUTES` (tratada pelo handler 401) | OK | Teste de expiração em tempo real não executado (deferido) |
| Propriedade/isolação de usuário | `test_postgres_client_scope`, `test_tenant_isolation_api`, `test_real_postgresql_pagination_provenance_and_isolation` (PostgreSQL real, 1 passed) | OK | Multi-usuário real no VPS |
| Dashboard | `/system/status` 200; rótulo "sandbox · env"; barra de segurança "LIVE=false · KILL=true · AUTONOMIA=false · NEURAL=false · PRODUÇÃO=NÃO" renderizada do snapshot real | OK | — |
| Dados de mercado | `/market`, `/market/candles/catalog` 200; BTCUSDT exibido a partir do feed simulado | OK | Feed Binance real no VPS |
| Decisão da IA | Snapshot do WS inclui `safety.live_trading_enabled=false` e 12 gates; exibição de decisão verificada no browser | OK | Modelos sintéticos → `NEURAL=false` |
| Configuração de estratégia / risco | Endpoints roteados e autenticados; painéis carregam sem 5xx | OK (render) | Sem teste de edição ponta a ponta neste Sandbox |
| Paper trading manual | Botão de ordem manual → backend responde `{"status":"rejected","reason":"negociação manual desabilitada"}` (UI mostra a rejeição) | OK (fail-closed) | Execução efetiva manual requer `MANUAL_TRADING_ENABLED=true`, fora do escopo de staging |
| Paper trading autônomo | `AUTONOMOUS_TRADING_ENABLED=false`; worker e engine rodam com autonomia desligada | OK (fail-closed) | Validação de ciclos autônomos prolongados no VPS |
| Histórico de ordens / posições | `test_b16_frontend_history`, `/system/...` paginação com proveniência (PostgreSQL real) | OK | Volume real no VPS |
| Ledger / performance | Endpoints servidos, reconcilição coberta por 14 testes | OK | — |
| Gestão de credenciais de exchange | `test_exchange_credentials` API + `security/exchange_credential_service` (6), `user_credential_vault` (2) | OK (cifrado) | KMS AWS real: bloqueador externo |
| Autenticação WebSocket | **Defeito encontrado e corrigido** (ver abaixo). E2E: "WebSocket conectado"; sem token → 403 ou fechamento; token errado → 1008; `?token=` recusado | OK | Upgrade WS atrás de proxy público no VPS |
| Tratamento de erros | Browser: **0 erros JS**, **0 respostas HTTP 5xx** durante o fluxo completo | OK | — |
| Saúde do sistema | `/readyz` 200, `/system/status` 200 | OK | Health checks do VPS (bridge) |

## Defeito corrigido: WebSocket do dashboard travado no navegador

`api/routers/engines.py::dashboard_websocket` aguardava o primeiro frame de autenticação **antes** de `accept()`. Navegadores (RFC 6455 §4.1) só enviam frames depois do `101 Switching Protocols`; logo, atrás do nginx, o dashboard ficava em "Conectando…" até cair para o polling.

Correção mínima: `accept()` primeiro; espera limitada a 10 s pelo primeiro frame; nenhum dado é enviado antes da autenticação; token inválido/errado/esquema incorreto → `close(1008)`; `?token=` na URL continua recusado antes do `accept()`. Regressão de foco: `test_websocket_auth`, `test_b4_websocket`, `test_b7_frontend_api`, `test_b16_frontend_history`, `test_b17_1`, `test_application_factory`, `test_api` → 65 passed, 1 skipped. Contrato formal em `tests/test_b19_1_release_contract.py`.

## Dados fixos / interfaces apenas simuladas

- Não foi encontrado **dado fixo (hardcoded) de mercado ou decisão** no frontend; tudo é consumido da API.
- O feed é **simulado por configuração** (`BINANCE_MODE=simulated`), como exige o Sandbox. Modelos são sintéticos e marcados `NEURAL=false`. Isso é limitação de ambiente, não de contrato.
- Limitação técnica: a CSP (`script-src 'self'`) bloqueia `wait_for_function` do Playwright com string; o E2E usa polling no lado Python. A CSP permanece estrita (não foi afrouxada).

## Conclusão

Contrato frontend/backend verificado em três níveis (estático, API via proxy, browser real). Um defeito crítico de integração foi encontrado e corrigido. A validação completa da UI em produção (proxy público, feed real, KMS, revogação de sessão) permanece para o VPS.
