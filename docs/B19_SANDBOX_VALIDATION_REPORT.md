# B19 — Relatório de Validação no Sandbox

Ambiente: Sandbox Manus (ARM64 Linux, Python 3.12, Node 22, Docker host-net), 2026-12-27. Regra do projeto: o Sandbox valida lógica, contratos e integração leve; testes prolongados, KMS real, Testnet contínua e operação ao vivo pertencem ao VPS.

## 1. Suíte completa (árvore principal, com modelos e PostgreSQL locais)

Comando: `pytest -q --deselect tests/test_b16_frontend_history.py::test_real_postgresql_pagination_provenance_and_isolation` com `TEST_DATABASE_URL` local.

| Execução | Resultado |
|---|---|
| Antes das correções | 1 failed / 937 passed / 8 skipped / 1 deselected |
| Falha encontrada | `tests/test_b19_2_react_contract.py` (comentário JSX com texto que o parser de contrato interpretava) — corrigido |
| Arquivo de contrato após correção | 8 passed |
| Nova execução completa | 938 passed, 0 failed, 8 skipped, 1 deselected |

## 2. Simulação do job `test` do CI (worktree limpa `ae5df3c`, sem `models/`, sem PostgreSQL)

```
917 passed, 30 skipped in 168 s
```

Os 30 skips são opt-in documentados: PostgreSQL/RLS (`TEST_DATABASE_URL` ausente fora do serviço PostgreSQL do CI), Testnet/WS Testnet (sem credenciais no CI), e preflight com candidatos B12 (`local_model_artifacts`). Zero falhas e zero erros: o defeito do `master` (5 falhas/15 erros por dataset e modelos ausentes) está eliminado.

## 3. Build e imagem do frontend

| Passo | Resultado |
|---|---|
| `npm ci` + `npm run build` | 94 módulos, ~295 kB (95 kB gzip), sem sourcemaps |
| `react_api_contract_check.py` | CONTRACT_OK: 67 rotas HTTP + 1 WS expostas, 9 caminhos usados pelo frontend, todos resolvidos |
| `docker build Dockerfile.frontend` | imagem `zia-trader-frontend:b19.2-rc` `sha256:ffe7411fc312898ab58c315fd6af2b2c70592a838b6171b62b0882c0dcd07335` |
| Smoke na imagem | `GET /app/` → `<div id="root"></div>` |

## 4. E2E no navegador (Chromium headless via nginx TLS, stack `zia-b192`)

Script `scripts/sandbox/b19_2_react_browser_e2e.py`; evidências em `docs/evidence/b19_2/react_browser_acceptance.json` e `react_dashboard.png`.

| Verificação | Resultado |
|---|---|
| Login errado | Mensagem de erro, sem token |
| Login `sandbox` | 200, token em `sessionStorage` |
| Barra de segurança | `LIVE=false · KILL=true · AUTONOMIA=false · MANUAL=false · NEURAL=false · WS=conectado` |
| Saldo / PnL | 10.000,00 (saldo inicial do broker virtual) |
| Gates | 0/12 aprovados (modo Sandbox) |
| Painel de credenciais | `database_auth_not_enabled` (503 esperado em modo env) |
| Logout | token removido |
| Erros JS / 5xx inesperados | 0 / 0 |
| Resultado | **PASSED** |

O E2E do painel legado `/` (b19.1) foi re-executado e continua PASSED.

## 5. Integrações externas (leitura)

`scripts/sandbox/teste_conexao.py` com credenciais do usuário em `.env` (chmod 600, gitignored, não versionado): Binance Testnet HTTP 200, `canTrade=true`, `canWithdraw=true`, saldo USDT 8.443,70 e BTC 1,03276. Os 13 testes opt-in (KMS real, Testnet, WS Testnet) passaram. Nenhuma ordem foi enviada.

## 6. Não executado (pendente / VPS)

Modo `database` + KMS em produção, RLS com múltiplos tenants reais, proxy público atrás do VPS, testes prolongados de estabilidade, MT5/outros brokers, teste ao vivo. Nenhum teste pesado ou de estresse foi rodado, conforme autorização.
