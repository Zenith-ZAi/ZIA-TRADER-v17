# B19 — Relatório de Consolidação do Repositório (Engineering Change Log)

Repositório: `Zenith-ZAi/ZIA-TRADER-v17` · Branch: `upgrade/b19-repository-consolidation` · Base: `master` @ `c47173b` (tag `v17.0.0-b19.1-rc1` = `038a117`) · Data: 2026-12-27 (AST) · Ambiente: Sandbox Manus (ARM64, Docker host-net)

## 1. Sumário executivo

A auditoria encontrou **dois defeitos reais que deixavam o `master` vermelho no GitHub**, mesmo com o relatório B19.1 dizendo "930 passed":

1. **Job `secrets` sempre falhou**: o tarball do gitleaks era salvo com nome diferente do que aparece no arquivo de checksums, então `sha256sum -c` não lia nenhum arquivo e saía com erro. Além disso, o `gitleaks detect` sem escopo percorria todo o histórico, onde existem 15 achados triados como falsos positivos de 2025.
2. **Job `test` falhou com 5 falhas e 15 erros**: os testes B14/B17.3/B17.4 dependem de `data/raw/binance/spot/*.csv.gz` e `models/b12_candidates/` (374 MB), ambos fora do Git. Esses testes só passavam no Sandbox porque os arquivos existiam localmente. **A alegação "930 passed" de `038a117` era verdadeira só no Sandbox e não era verificável no CI** (a execução de `038a117` no CI foi cancelada pela concorrência).

Além disso, o PR #49 (painel React) foi integrado com **correções de contrato**: o código original chamava endpoints inexistentes (`/exchanges/*`, `/api/token`), fazia login com e-mail (o backend usa `username`), exibia métricas fixas e não tinha CI. Os PRs #35–#38 (passkeys, vault, gateway, ledger schema) **não foram integrados**: são PRs de novembro (#35–#37 drafts, #38 aberto), 13 commits atrás do `master`, com implementações paralelas e migrations irmãs; exigem decisão humana (ver `B19_PR_INTEGRATION_MATRIX.md`).

## 2. Commits desta branch

| Commit | Tipo | Conteúdo |
|---|---|---|
| `28d512b` | `fix(ci)` | gitleaks reparado (nome do asset, checksum com falha explícita, versão do binário, escopo só em commits novos), datasets certificados versionados, marker `local_model_artifacts`, job `frontend`, smoke `/app/` na imagem |
| `ae5df3c` | `feat(frontend)` | painel React do PR #49 corrigido, Dockerfile multi-stage, nginx `/app/`, compose configurável, E2E e `teste_conexao.py` |
| (docs) | `test` / `docs` | `tests/test_b19_2_react_contract.py` e os cinco relatórios B19 |

## 3. Change log detalhado

| Arquivo | Origem | Comportamento anterior | Novo comportamento | Motivo | Dependências | Testes | Resultado | Riscos remanescentes |
|---|---|---|---|---|---|---|---|---|
| `.github/workflows/ci.yml` (secrets) | master | Asset `gitleaks.tar.gz`; `grep … \| sha256sum -c -` (falha silenciosa possível; aqui falha sempre); `gitleaks detect` sem escopo | Asset com nome oficial; checksum obrigatório (`test -n`) e conferido; `gitleaks version`; `gitleaks git --log-opts=<antes>..<sha>` ou `origin/<base>..HEAD` | Job vermelho; checksum frágil | actions/checkout fetch-depth 0 | PR desta branch (CI) | Pendente (roda no PR) | Triagem histórica completa só manual |
| `.github/workflows/ci.yml` (frontend) | novo | — | Job `frontend`: `npm ci`, `npm run build`, sem sourcemaps, `react_api_contract_check.py` | React sem CI | Node 22, `actions/setup-node@a0853c2` (v5, SHA verificado) | CI | Pendente (roda no PR) | — |
| `.github/workflows/ci.yml` (container) | master | Só build estático | Passo que sobe a imagem e exige `<div id="root"></div>` em `/app/` | Provar que o build React entra na imagem | Dockerfile.frontend | CI | Pendente | — |
| `.gitignore` | master | `data/raw/` inteiro ignorado | Ignora conteúdo, mas versiona `data/raw/binance/spot/*.csv.gz` | Testes B17.3/B17.4 precisam do arquivo | Manifesto `data/manifests/binance_spot_1h_2022-01_2025-11.json` | `test_b17_3_strategy_validation` (SHA, 34.319 linhas, 1 gap) | 917 passed em worktree limpa | Arquivos ~1,6 MB no Git |
| `data/raw/binance/spot/{BTC,ETH}USDT-1h-2022-01_2025-11.csv.gz` | B1/B17.3 (local) | Não versionado | Versionado, certificado por SHA-256 no manifesto | CI não tinha dataset | Manifesto | Idem | Idem | Dados públicos Binance (data.binance.vision) |
| `pytest.ini` | master | Sem markers | `markers = local_model_artifacts` | Classificar testes que dependem de artefatos grandes | — | — | — | — |
| `tests/test_b14_integration.py` | master | 2 testes falham sem `models/` | `@pytest.mark.local_model_artifacts` + `skipif` com motivo quando `models/b12_candidates` ausente | 374 MB não entram no Git | `ai/preflight.py` | Suíte limpa | 0 failed | Cobertura de preflight com candidatos reais só em Sandbox/VPS |
| `frontend/**` (27 arquivos) | PR #49 `feat/integrar-frontend` @ `6895314` | Endpoints inexistentes, login por e-mail, métricas fixas, sem CI | Ver `frontend/ANALYSIS.md` | Integrar com backend real | FastAPI (`/token`, `/users/me`, `/system/status`, `/ws/dashboard`, `/exchange-credentials`) | `test_b19_2_react_contract.py` (8), E2E browser | 8 passed; E2E PASSED | E2E atrás de proxy público: VPS |
| `frontend/src/utils/apiConfig.js` | novo | — | Base URL mesma origem ou `VITE_API_BASE_URL`; URL do WS | Contrato | — | contrato | ok | — |
| `frontend/src/utils/axiosConfig.js` | PR #49 | baseURL `/api`, localStorage, redirect `/login` | baseURL raiz, token em `sessionStorage`, 401 → evento | Rotas reais | AuthContext | contrato + E2E | ok | Modo `env` sem revogação server-side (documentado) |
| `frontend/src/context/AuthContext.jsx` | PR #49 | E-mail + `fetch('/api/token')` | `username` + `URLSearchParams` em `/token`, `GET /users/me`, restauração de sessão | Contrato | axios | contrato + E2E (401 errado, 200 certo) | ok | — |
| `frontend/src/services/exchangeService.js` | PR #49 | `/exchanges/{binance,coinbase,kraken}/…` | `/exchange-credentials` (list/create/validate/remove) | Endpoints inexistentes; só Binance suportado | `security/exchange_credential_service.py` | contrato + E2E (503 esperado em modo env) | ok | Prova com `AUTH_MODE=database`: VPS |
| `frontend/src/pages/Dashboard.jsx`, `MainContent.jsx` | PR #49 | Métricas fixas | `/system/status` a cada 15 s + WS autenticado (1º frame `b14_ws_auth_v1`, keepalive 20 s), saldo/PnL/posições/gates/modelos, barra de segurança | Dados reais | `api/runtime_services.py` | E2E: saldo 10.000, gates 0/12, WS conectado | ok | — |
| `frontend/src/components/{Header,Sidebar}.jsx` | PR #49 | "Produtos/Vendas/Usuários" | Status, credenciais, link para `/` | Navegação fictícia | — | contrato | ok | — |
| `frontend/package.json` + `package-lock.json` | PR #49 | React 18.2/Vite 5/axios 1.6 com `^`; lock ignorado | React 19.3.1, Vite 8.4.6, plugin-react 6.4.0, axios 1.23.0 exatos; lock versionado | Build reprodutível; deps atuais | npm 10 | build | 94 módulos, 295 kB (95 kB gzip) | Rolldown (Vite 8) sem `manualChunks` objeto |
| `frontend/vite.config.js` | PR #49 | Proxy `/api` com rewrite | `base: '/app/'`, proxy de dev para as rotas reais + `/ws` | Servir em `/app/` | nginx | build | ok | — |
| `Dockerfile.frontend` | master | Uma etapa, só `web/` | Duas etapas: `node:22-alpine@sha256:83d923b3…` → `dist/` em `/usr/share/nginx/html/app/`; nginx não-root | React na imagem | — | build local + CI | imagem `sha256:ffe7411f…` | Tamanho da imagem maior |
| `deploy/frontend-nginx.conf`, `frontend-nginx.sandbox-hostnet.conf` | master | Só `/` | `/app` → 301 `/app/`; `/app/assets/` cache 1 h; `/app/` fallback SPA | Servir React; `proxy_pass $zia_api` com upstream em variável (nginx sobe mesmo sem o serviço `api`) | CSP do nginx (`script-src 'self'`) | E2E via nginx TLS; smoke CI | ok | Proxy via rede bridge validado só no VPS |
| `deploy/frontend-nginx-main.conf` | novo (B19.2) | — | `resolver 127.0.0.11` (DNS do Compose) | | nginx não inicializa sem upstream resolvido (CI) | | smoke CI | | — |
| `docker-compose.yml` | master | Imagens fixas | `APP_IMAGE`/`FRONTEND_IMAGE` configuráveis (defaults preservados) | Rollback/teste de imagem | — | E2E stack `zia-b192` | ok | — |
| `scripts/ci/react_api_contract_check.py` | novo | — | Extrai rotas FastAPI estáticas (decoradores + prefixos) e caminhos do frontend; falha se algum não casar | Contrato sem dependências no CI | — | CI frontend job, `test_b19_2` | CONTRACT_OK (67 rotas HTTP, 1 WS, 9 caminhos) | Parser estático (rotas dinâmicas não vistas) |
| `tests/test_b19_2_react_contract.py` | novo | — | 8 testes de contrato do painel | Regressão | — | — | 8 passed | — |
| `scripts/sandbox/b19_2_react_browser_e2e.py` | novo | — | E2E Chromium do `/app/` | Evidência real | Playwright | — | PASSED | Usa `/usr/bin/chromium` |
| `scripts/sandbox/teste_conexao.py` | pedido do usuário | — | Leitura Testnet via `.env` | Verificação | python-dotenv | execução | USDT 8.443,70 · BTC 1,03276 | — |
| `docs/*.png` do PR #49 | PR #49 | Substituíam `live_trading_architecture.png` por versão antiga | **Não integrados** | Master tem versão atual | — | — | — | — |

## 4. Commits de origem

| Origem | SHA | Integrado? |
|---|---|---|
| `feat/integrar-frontend` (PR #49) | `29d045b`, `6895314` | Pasta `frontend/` integrada **com correções**; docs PNG não |
| `feature/gate-authoritative-ledger-foundation` (PR #38) | `9da038c`, `10f9d3a`, `fd062a5` | Não — aguarda decisão |
| `feature/gate-credential-vault` (PR #36) | `f442b96` | Não — master tem vault próprio (`security/credential_vault.py`, `envelope_vault.py`, `user_credential_vault.py`, `migrations/versions/`; linha única em `b16f4a9c8e21`) |
| `feature/gate-exchange-gateway` (PR #37) | `37bcd62`, `252ecb7` | Não — empilhado em #36 |
| `feature/gate-passkey-auth` (PR #35) | `c83cb1b`, `572c8d9`, `b58b6a3` | Não — feature ausente no master; aguarda decisão |
