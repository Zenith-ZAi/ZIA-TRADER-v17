# ENGINEERING_B19_5_FINAL_SANDBOX_READINESS_REPORT

**Projeto:** ZIA-TRADER-v17 · **Repositório:** `Zenith-ZAi/ZIA-TRADER-v17`
**Fase:** B19.5 — Final Sandbox Consolidation & VPS Readiness
**Branch:** `engineering/b19-5-final-consolidation` · **PR:** consolidado, **sem merge automático**
**Data:** 2026-12-31 · **Ambiente:** Manus Sandbox (Ubuntu, Python 3.12.3, Node 22.23.4, PostgreSQL 16, Redis 7 local)

**Decisão final:** **READY FOR CONTROLLED VPS STAGING** — produção **NOT ACCEPTED**.
`LIVE_TRADING_ENABLED=false` · `LIVE_KILL_SWITCH=true` · nenhuma ordem real enviada.

---

## 1. Baseline e commit final

| Item | Valor |
|---|---|
| Baseline (master) | `ffcf62090086f52869b151ed83490b6025834b5e` (merge do PR #56, B19.4; CI de push em master `success`) |
| Commit de implementação B19.5 | `ddf75f4` (código, testes, compose, frontend, script de rollback) |
| Commit de documentação/estado | ver `git log` da branch (commit `docs(b19.5)`) |
| PRs obsoletos | **#37** e **#49** já fechados (2026-12-30T01:26:41Z/42Z); **0 PRs abertos** antes desta fase |
| Branches remotas antigas | **38 apagadas** após verificação (fast-forward em master ou PR já MERGED/CLOSED); SHAs registrados em `docs/evidence/b195/deleted_branches.txt`; mantidas `master`, `main`, `development` |

## 2. Mudanças implementadas

| Arquivo | Comportamento anterior | Novo comportamento | Testes |
|---|---|---|---|
| `infra/binance_public_gateway.py` (novo) | Dados públicos Binance dispersos no coletor; sem sync de relógio, peso 1M, 418, book/trades/filtros públicos | Gateway público real-market (`data-api.binance.vision`): klines fechadas com dedupe/frescor, ticker/24h/volume, order book com spread, aggTrades deduplicados, `exchangeInfo` com filtros, volatilidade realizada, sync `/api/v3/time`, peso `X-MBX-USED-WEIGHT-1M`, cooldown 418, `Retry-After` 429, backoff limitado com jitter, proveniência `real_market` + SHA-256; builder e normalizador de WS (`wss://data-stream.binance.vision/stream`) com dedupe por update id, descarte de eventos obsoletos e reconexão com backoff | `tests/test_b195_public_gateway.py` (9) |
| `execution/symbol_rules.py` (novo) | Filtros parseados apenas no adaptador sandbox | Parser `exchangeInfo` compartilhado (PRICE_FILTER, LOT_SIZE, MARKET_LOT_SIZE, NOTIONAL/MIN_NOTIONAL, MAX_NUM_ORDERS) com `Decimal`, floor de qty/tick e checagem de notional | gateway + Testnet |
| `execution/binance_testnet_execution_adapter.py` (novo) | Somente leitura Testnet; ordens apenas no adaptador sandbox sem caps explícitos | Adaptador **dedicado de execução Testnet**, separado do read-only: autorização explícita (`TestnetExecutionAuthorization`), rejeição de LIVE ligado, hosts `testnet.binance.vision` apenas, caps por ordem/sessão/símbolos/ordens abertas, validação de filtros, client order id determinístico, idempotência, **POST nunca reenviado** (reconciliação por `origClientOrderId` → `UNKNOWN` se não confirmado), status/cancel, fills parciais, rejeições mapeadas, `emergency_stop()` (cancela ordens abertas e bloqueia novas), `ledger_facts()` para o ledger autoritativo com `environment="testnet"` | `tests/test_b195_testnet_execution_adapter.py` (7) |
| `infra/external_providers.py` (novo) | CoinGecko/GDELT/Alpha Vantage/NewsAPI via `news_processor`; FRED e brapi ausentes; arquivos Binance só em script | Interface comum `ProviderResult` (ok/cached/disabled/missing_credentials/unavailable/invalid_response/rate_limited) para CoinGecko, GDELT, FRED, brapi, Alpha Vantage, NewsAPI e arquivos históricos `data.binance.vision` (ZIP/CSV com SHA-256, rejeição de duplicados/candles inválidos); allowlist de host/path, token bucket por provedor, TTL cache, timeout, circuit breaker e `ExternalProviderRegistry.gather()` com isolamento de falhas; credenciais ausentes nunca derrubam o core | `tests/test_b195_external_providers.py` (7) |
| `docker-compose.vps.yml` | Sem limites de CPU/memória em api/worker/frontend/nginx | `deploy.resources.limits` (api 1.0 CPU/1g, worker 1.0/1g, frontend 0.5/128m, nginx 0.5/128m, configuráveis por env) e `pids_limit` no nginx; `LIVE_TRADING_ENABLED=false` preservado | `test_b195_ledger_infra_frontend.py` |
| `scripts/deploy_rollback.sh` (novo) | Rollback de deploy inexistente | Dry-run por padrão; recria somente api/worker/frontend com imagens anteriores via `up -d --no-deps`; nunca executa `down`/`down -v`; rollback de schema apenas via `db_restore.sh` com backup pré-deploy | idem |
| `frontend/src/components/OperationsPanels.jsx` | `GET /market` sem `symbol` (422 garantido) | Campo de símbolo validado `[A-Z0-9]` (default do broker) e snapshot com preço/bid/ask; payload completo explícito, sem dados inventados | contrato React + build |
| `frontend/src/pages/Dashboard.jsx` + CSS | Badge só LIVE/TESTNET/SIMULATED | Badge SIMULATED/BACKTEST/TESTNET/LIVE e `LIVE OFF` visível; LIVE desligado destacado | idem |

## 3. Evidências de integração

- **Suíte completa (PostgreSQL 16 + Redis 7 reais):** `1012 passed, 0 failed, 11 skipped` (197,82 s).
- **Worktree limpa (`ci_simulate.sh`, commit `ddf75f4`):** `1012 passed, 0 failed, 11 skipped` (192,74 s) — sem dependência de artefatos locais.
- **Focados B19.5:** `tests/test_b195_*.py` → `28 passed, 0 failed, 0 skipped`.
- **Compilação estática:** `python -W error::SyntaxWarning -m compileall` → 0 erros.
- **Alembic:** cabeça única `d8a11c4e52f0`, `upgrade head` limpo, `alembic check` → `No new upgrade operations detected` (nenhuma migration nova em B19.5).
- **Contrato React ↔ FastAPI:** `CONTRACT_OK` (todos os caminhos do painel existem no backend).
- **Build React:** `vite build` PASSED, 0 arquivos `.map`.

## 4. Auditoria das seções A–O

| Seção | Componente | Classificação B19.5 | Evidência / observação |
|---|---|---|---|
| D | Gateway público real-market (REST/WS) | IMPLEMENTED · LOGICALLY VALIDATED | Testes determinísticos com `MockTransport`; sem chamada de rede real nesta fase (sem credenciais, desnecessário para dados públicos) |
| D | Separar real-market de Testnet | EXTERNALLY VALIDATED (hosts) | Allowlists mútuas: gateway rejeita `testnet.binance.vision`; adaptadores Testnet rejeitam `data-api`/`api.binance.com` |
| E | CoinGecko, GDELT, Alpha Vantage, NewsAPI, FRED, brapi, arquivos Binance | IMPLEMENTED · LOGICALLY VALIDATED | Free tiers documentados; chaves FRED/Alpha Vantage/NewsAPI ausentes → `missing_credentials` sem crash |
| E | Verificação de limites gratuitos em produção | VPS VALIDATION REQUIRED | Limites mudam; conferir documentação oficial antes do soak |
| F | Adaptador de execução Testnet | IMPLEMENTED · LOGICALLY VALIDATED | 7 testes; `BinanceSpotAdapter` sandbox continua separado |
| F | Execução real Testnet (ordens virtuais reais) | **BLOCKED** | `BINANCE_TESTNET_KEY/SECRET` ausentes no Sandbox; nenhuma ordem enviada |
| G | Pesos aprovados 0.30/0.30/0.40 e HOLD fail-closed | EXTERNALLY VALIDATED (B19.4, suíte reexecutada) | `test_b194_ai_and_infra_integrity.py` passou |
| G | Treino pesado / qualificação OOS | VPS VALIDATION REQUIRED | Fora do escopo Sandbox |
| H | Backtest determinístico com custos | IMPLEMENTED (existente) · LOGICALLY VALIDATED | Limitações: sem book/impacto, friction desligada por padrão, pattern memory sem filtro temporal (ver §7) |
| I | Gates G1–G12 | EXTERNALLY VALIDATED (testes existentes) | Lacunas de cobertura negativa listadas em §7 |
| J | Ledger autoritativo + isolamento de backtest | IMPLEMENTED · LOGICALLY VALIDATED | Backtest não pode existir como conta de ledger (CHECK); mistura `simulated`/`testnet`/`production` bloqueada |
| J | Ingestão automática de fills Testnet → ledger | IMPLEMENTED (adapter) · PENDING (integração com ordem real) | `ledger_facts()` pronto; BLOCKED até execução Testnet real |
| K | Painéis React | IMPLEMENTED · LOGICALLY VALIDATED | Correção `/market?symbol=`; badges de ambiente; LIVE OFF visível; painéis ausentes listados em §7 |
| L | Infraestrutura VPS | IMPLEMENTED (compose/nginx/health/backup) + rollback novo | Limites de recursos adicionados; TLS/firewall/KMS reais = VPS |
| L | TLS público, firewall, KMS/IAM real, Docker secrets | PENDING | Provisão manual na VPS |
| M | Suíte completa e skips | EXTERNALLY VALIDATED | Ver §5 |
| N/O | Documentação e relatório | IMPLEMENTED | Este relatório, test evidence, tracker e estado |

## 5. Testes anteriormente ignorados (28 → 11)

Com Redis 7 real no Sandbox (`ZIA_REDIS_TEST_URL`), 17 skips de Redis foram executados e passaram. Restam 11:

| Teste | Motivo | Dependência | Risco | Resolução |
|---|---|---|---|---|
| `test_aws_kms_integration.py:49,57` | Sem `ZIA_AWS_KMS_KEY_ID` | AWS KMS real | Médio (cofre) | VPS: CMK + IAM dedicado |
| `test_b4_real_integrations.py:85,136` | Idem | AWS KMS real | Médio | VPS |
| `test_b14_integration.py:107,127` | Candidatos de modelo (~374 MB) fora do Git | Artefatos de modelo | Baixo (CI por design) | VPS: treino/registro real |
| `test_b18_infrastructure_security.py:131` | Sem CLI Docker no Sandbox | Docker | Baixo | Executado no GitHub Actions CI |
| `test_b4_real_integrations.py:169,186,203`, `test_b4_user_data_stream.py:176` | Sem `BINANCE_TESTNET_KEY/SECRET` | Credenciais Testnet | Médio | Fornecer chaves Testnet para validação externa (execução = BLOCKED hoje) |

## 6. Status externo

| Item | Status |
|---|---|
| APIs externas gratuitas | Adaptadores validados logicamente; nenhuma chamada real com chaves nesta fase |
| Execução Testnet | **BLOCKED** (sem credenciais; sem autorização operacional) |
| AWS KMS/IAM | PENDING (VPS) |
| TLS/domínio/firewall | PENDING (VPS) |
| Soak ≥ 72 h, treino pesado, OOS | VPS VALIDATION REQUIRED |

## 7. Bloqueadores e limitações remanescentes

1. Credenciais Testnet e AWS KMS/IAM reais não disponíveis → validação externa BLOCKED/PENDING.
2. `ai/ensemble_model.py` retorna HOLD/0,5 em drift/inferência inválida e o motor registra `status="ready"`; com os demais votos, pode permitir BUY. Corrigir propagando `invalid_output`/`model_drift_hold` antes do uso operacional.
3. Gate G12/auditoria: falha de persistência do gate força HOLD, mas ausência de writer não; avaliar fail-closed estrito na VPS.
4. `core/pattern_memory.py` consulta padrões globais sem filtro temporal → risco de leakage em backtest.
5. Painéis ainda ausentes no frontend: ordens, estratégia customizada, reconciliação detalhada, readiness detalhado, MFA/passkey completo.
6. Ledger: `fees_included`/`funding_included` podem ficar verdadeiros em período balanceado sem fatos de fee/funding.
7. Frontend de autenticação ainda usa `/token` (legado) além do fluxo `/auth/login`.

## 8. Checklist de deploy VPS (staging controlado)

1. Provisionar VPS, DNS, TLS válido (`0700`), firewall (80/443 apenas; Prometheus/metrics internos).
2. Criar arquivo de ambiente protegido (chmod 600) a partir de `.env.staging.example`; `AUTH_MODE=database`, `LIVE_TRADING_ENABLED=false`, `LIVE_KILL_SWITCH=true`.
3. Rotacionar todas as chaves expostas anteriormente (Testnet, CoinGecko, Alpha Vantage, NewsAPI, FRED, brapi).
4. Configurar AWS KMS (`CREDENTIAL_VAULT_BACKEND=aws-kms`, CMK dedicada) e testar store/retrieve/rotate/revoke.
5. `scripts/vps_preflight.py --strict`; `db-init` (alembic) antes de api/worker.
6. Backup pré-deploy (`scripts/db_backup.sh`); limites de recursos via `*_CPU_LIMIT`/`*_MEMORY_LIMIT`.
7. Monitorar `/livez`, `/readyz`, métricas Prometheus e alertas ≥ 72 h em modo shadow/paper.
8. Somente após aceitação formal: avaliar execução Testnet real com `TestnetExecutionAuthorization` limitada.

## 9. Rollback

1. Código: `git revert -m 1 <merge-sha>` ou tag `v17.0.0-b19.1-rc1` (`c47173b`).
2. Containers: `scripts/deploy_rollback.sh --to-api-image <digest> [--to-frontend-image <digest>]` (dry-run; `--apply` após aprovação). Nunca `down -v`.
3. Schema: `scripts/db_restore.sh <backup.dmp>` do backup pré-deploy.

## 10. PR e merge

PR consolidado aberto para `master` com este relatório. **Sem merge automático**: aguarda revisão, CI do GitHub Actions verde e autorização explícita do usuário.
