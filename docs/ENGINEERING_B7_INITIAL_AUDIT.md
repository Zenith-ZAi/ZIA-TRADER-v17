# ENGINEERING_B7_INITIAL_AUDIT

Data: 2026-12-10 (UTC) · Sandbox Manus · Branch `master` · HEAD `649a763`.
Nenhum código foi alterado antes desta matriz. B7 é uma fase de
**desenvolvimento e validação funcional no Sandbox**, não de produção, soak ou
treino ilimitado.

## 1. Recursos do Sandbox

| Recurso | Estado encontrado | Conclusão |
| --- | --- | --- |
| CPU | 6 vCPU `Neoverse-N1`, 1 thread/core | Suficiente para smoke e testes limitados; não para benchmark pesado |
| RAM | 9,2 GiB total, ~7,7 GiB disponível | Suficiente para API + testes; evitar múltiplos workers/treinos |
| Disco | 48 GiB, 34 GiB livres (29% usado) | Suficiente para artefatos e logs limitados |
| Python | 3.12.3 no `.venv` | OK |
| Dependências | 127 pacotes; `pip check` sem conflitos | OK |
| Node | v22.23.4 / npm 10.9.9 | Disponível para tooling, mas frontend será sem build |
| PostgreSQL | 16 em `127.0.0.1:5432`, `accepting connections` | OK |
| Redis | 7 em `127.0.0.1:6379`, `PONG` | OK |
| GPU | ausente | Não usar GPU; não alegar treino GPU |
| Serviços de background | `containerd`, Redis, runtime do Sandbox; nenhum worker de trading dedicado | B7 usará processos limitados e harnesses, não worker 24/7 |
| Permissões | `models/`, `data/`, `docs/evidence/` graváveis por `ubuntu` | OK |

O `systemctl` do PostgreSQL aparece inativo porque o serviço foi iniciado
manualmente; a conectividade real foi verificada por `pg_isready`.

## 2. Inventário de código

| Área | Arquivo/rota | Estado encontrado | Ação B7 |
| --- | --- | --- | --- |
| API | `api/application.py` + routers | FastAPI com health, auth, operações, mercado, engines, WS | Reutilizar contratos |
| Auth legado | `POST /token`, `GET /users/me` | `AUTH_MODE=env/demo` para desenvolvimento | Usar em teste funcional, sem segredo em repo |
| Auth B4 | `/auth/*` | Banco, sessão, refresh, CSRF, MFA | Preservar; não substituir |
| Runtime | `api/application_runtime.py` | DB + TradingManager no lifespan; `AUTO_START_ENGINES=false` | Smoke controlado |
| Frontend | — | **AUSENTE** (`find` não encontrou `package.json`, Vite, Next ou HTML) | Implementar UI estática mínima, sem duplicar arquitetura |
| Mercado | `/market`, `/core/analyze`, `/core/sync` | Dados reais/simulados via `MarketConnector` | UI consome somente leitura |
| Decisão | `core/engine.py`, `core/decision_snapshot.py` | BUY/SELL/HOLD, HOLD por cobertura, snapshot/auditoria | Preservar |
| Modelos | `models/*.pt`, `ensemble_metadata.json` | B5 sintéticos ativos; B6 reais rejeitados | Inferência limitada; nenhum B6 promovido |
| Risco | `risk/risk_ai.py`, `core/risk_guard.py` | Validação de ordem, limites, kill switch | Preservar |
| Ordens | `execution/order_manager.py` | confirmação, idempotência, risco, execução | Testar lifecycle |
| Execução | `execution/execution_engine.py` | fills parciais, ledger, reconciliação | Testar lifecycle |
| Exchange | `execution/exchange_connector.py` | `BINANCE_MODE=simulated` por default; Testnet/Demo permitidos | Nenhuma ordem real |
| Ingestão | `scripts/dataset/*`, `/market-data/collect` | B1 real e fontes públicas | Validar dados B1, sem substituir por sintético |
| Testes | `tests/` | 725 passed na B6; B5 lifecycle/resiliência | Adicionar testes B7 |

## 3. Dependências e gaps

| Dependência | Necessária para | Estado | Ação |
| --- | --- | --- | --- |
| Frontend | UI de login/dashboard/posições/ordens/logs | **AUSENTE** | Criar `web/` estático e servir pela FastAPI |
| Contrato de auth | Login funcional no Sandbox | `/token` env/demo + `/auth/login` DB | Testar `/token` com env de teste, sem hardcode |
| Runtime DB | API + ledger + posições | SQLite default; Postgres disponível | Smoke com SQLite temporário; Postgres na suíte |
| Redis | cache/rate limit | ativo | Smoke e testes existentes |
| Dados B1 | inferência/validação real | arquivos em `data/raw`; manifesto | Reutilizar loader/proveniência |
| Modelos | inferência limitada | sintéticos ativos; reais rejeitados | Não promover; medir latência e decisão |
| Lifecycle | BUY/SELL/HOLD, fills, falhas | código e testes B5/e2e existentes | Harness B7 + UI manual order |
| Browser | teste visual | Chromium disponível; Playwright/Selenium ausentes | Validar via HTTP/TestClient; não exigir browser |

## 4. Matriz de implementação B7

| Componente | Arquivo previsto | Critério de aceite |
| --- | --- | --- |
| UI estática | `web/index.html`, `web/app.js`, `web/styles.css` | Login, dashboard, mercado, posições, ordens, logs, loading/erro; token só em memória |
| Servir UI | `api/application.py` | `/ui` e assets; mesma origem; sem quebrar contrato de rotas |
| Testes UI/API | `tests/test_b7_frontend_api.py` | HTML/JS servidos; login; status autenticado; 401; CORS |
| Lifecycle smoke | `scripts/homologation/b7_functional_validation.py` | Bounded, SQLite temp, simulated exchange, BUY/SELL/HOLD, fills/falhas, restart |
| Evidência | `docs/evidence/b7_functional_validation.json` | Dados reais/artefatos, resultados e limites |
| Relatórios | `docs/ENGINEERING_B7_*.md` | Implementação, matriz, frontend, lifecycle, experimentos, testes e blockers |

## 5. Decisões de segurança

- `LIVE=false`, `KILL=true`, `SHADOW=true`, `NEURAL=false`.
- Nenhuma ordem Mainnet; `BINANCE_MODE=simulated` no smoke.
- Nenhum segredo em HTML/JS/repo; token em memória, nunca `localStorage`.
- Nenhum modelo B6 rejeitado promovido.
- Sem soak 24–72 h, sem stress, sem benchmark de concorrência em larga escala.
- Sem deploy, commit ou push.

## 6. Veredito da auditoria

`AUDIT PASSED` para iniciar a B7 no Sandbox, com o frontend como gap principal e
o runtime de trading já existente como base. A fase será declarada
`PARTIALLY_COMPLETED` se a UI ou o lifecycle funcional não puderem ser validados
sem infraestrutura externa; não será declarada `PASSED` apenas por ter testes
unitários.
