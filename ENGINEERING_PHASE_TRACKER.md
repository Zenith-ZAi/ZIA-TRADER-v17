# B19.4 — CORE INTEGRITY & ENGINEERING REFINEMENT: CONCLUÍDA (Sandbox)

Branch `engineering/b19-4-core-integrity` sobre baseline B19.3 (`ea0ebf3`). Entregas: `core/auth_scope_bridge.py`, `core/authoritative_ledger.py` + `GET /ledger/status`, `execution/binance_readonly_adapter.py` (validado read-only na Binance Spot Testnet, 0 ordens), painéis operacionais React (`frontend/src/components/OperationsPanels.jsx`), alinhamento `AUTH_MODE=database` em `docker-compose.vps.yml`/templates/Nginx, 12 diagramas (`docs/B19_4_ARCHITECTURE_DIAGRAMS.md`) e 5 relatórios (`docs/ENGINEERING_B19_4_*.md`). Validação em worktree limpa (PostgreSQL 16): **967 passed, 0 failed, 28 skipped**; `alembic` cabeça única `d8a11c4e52f0`; **PRODUÇÃO NOT ACCEPTED (READY FOR CONTROLLED VPS STAGING)**. PR consolidado aberto para `master` (sem auto-merge; PRs obsoletos #37/#49 aguardam autorização explícita).

# B17 — VALIDAÇÃO INTEGRADA

## B17.1 — Auditoria integrada: CONCLUÍDA (Sandbox)

## B17.2 — Decisão inteligente e rastreável: CONCLUÍDA (Sandbox)

## B17.3 — Validação histórica de estratégias: CONCLUÍDA (Sandbox)

Dados BTC/ETH locais certificados, splits cronológicos 60/20/20 com purge/embargo, replay causal e evidência por split. Nenhum ajuste de pesos ou escolha de parâmetros pelo teste.

## B17.4 — Pipeline integrado/lifecycle: CONCLUÍDA (Sandbox)

Pré-decisão causal B15/B16 fail-closed, Gates G1–G12 reais, OrderManager, broker virtual, ledger SQLite, idempotência/fills parciais/taxas/PnL/reconciliação/recovery e falhas de risco/feed/liquidez. Voto controlado rotulado e ControlledRisk explicitamente test doubles; real RiskAI fail-closed testado separadamente.

## B17.5 — Performance por categoria: CONCLUÍDA (Sandbox)

Métricas explícitas e agregação sem misturar categorias. Backtest técnico estrutural com seis retornos negativos; sem declaração de lucratividade e sem evidência histórica de modelos completos B15/B16.

**Status B17:** engenharia Sandbox validada; **PRODUÇÃO BLOCKED**. Requer treinamento/aprovação real de modelos, VPS/soak/latência/backup e autorização live. Base Git 649a763; sem commit/push/deploy.

# B18 — INFRAESTRUTURA E SEGURANÇA

## B18.1 — Auditoria de infraestrutura: CONCLUÍDA (Sandbox)
## B18.2 — Containerização: CONCLUÍDA (Sandbox; Compose up no VPS pendente)
## B18.3 — Segredos: CONCLUÍDA (Sandbox); saque desativado não comprovado
## B18.4 — Segurança da aplicação: CONCLUÍDA (Sandbox)
## B18.5 — Banco e persistência: CONCLUÍDA (restore real isolado 55 tabelas/1564 linhas)
## B18.6 — Observabilidade: CONCLUÍDA (métricas zia_b18_*, alertas, /livez /readyz)
## B18.7 — Resiliência leve: CONCLUÍDA (73 passed, 1 skipped)
## B18.8 — Preparação VPS: CONCLUÍDA (runbook, checklist, template de ambiente, DRP)
## B18.9 — Auditoria final: 925 passed, 0 failed, 8 skipped, 1 deselected; PG isolado 1 passed

**Status B18:** engenharia Sandbox validada; **PRODUÇÃO BLOCKED**. Sem commit/push/deploy. Evidência `docs/evidence/b18/`; relatório `docs/ENGINEERING_B18_INFRASTRUCTURE_SECURITY_REPORT.md`; continuidade `docs/ENGINEERING_B18_CONTINUITY.md`. Próxima unidade recomendada: B19, validação do Compose completo no staging VPS.

# ENGINEERING_PHASE_TRACKER

Fonte autoritativa de progresso. Última atualização: **2026-12-14**.
Branch: `master` · HEAD de baseline: `649a763`; B4–B12 no working tree, sem commit.

Legenda de status (não intercambiáveis): `IMPLEMENTED` · `TESTED` · `VERIFIED` ·
`INTEGRATED` · `APPROVED` · `BLOCKED`.

| Fase | Escopo | Status | Evidência |
| --- | --- | --- | --- |
| **0** | Auditoria e baseline protegido | `VERIFIED` | `ENGINEERING_PROTECTED_BASELINE.md`, `ENGINEERING_COMPLETION_AUDIT.md`; contratos conferidos no código |
| **1** | Sandbox e infraestrutura de teste | `VERIFIED` | `SANDBOX_ENVIRONMENT_REPORT.md`; `uv pip sync` + `uv pip check` (119 pacotes); `compileall`; suíte completa reproduzível |
| **2** | Registry e PostgreSQL | `TESTED` (integração) / parcialmente `VERIFIED` | PostgreSQL 16.15 local; 440 testes passam; concorrência do registry coberta por 5 testes novos; backup/rollback `pg_dump`↔`pg_restore` executado |
| **3** | Dataset, features e ensemble ML | `BLOCKED` (dados) | Features/schema `v2` `VERIFIED`; treino OOS real exige dataset autorizado — ausente |
| **4** | Detector de regime | `TESTED` / `BLOCKED` (OOS real) | Validação OHLC `VERIFIED` no código; avaliação OOS com dados autorizados pendente |
| **5** | LSTM e Transformer | `IMPLEMENTED` / `BLOCKED` | Treinadores presentes; sem artefato `v2` aprovado; runtime desabilitado |
| **6** | Módulos críticos ausentes | `PARTIALLY_IMPLEMENTED` | 8 itens; ver `ENGINEERING_COMPLETION_AUDIT.md` §Fase 6 |
| **7** | Integração completa | `BLOCKED` | Depende da Fase 6 e de serviços externos (exchange, Redis, VPS) |
| **B5** | Trading autônomo, Testnet, posições, risco, performance, resiliência | `PASSED` (engenharia/Testnet); performance econômica inconclusiva | Suíte **714 passed, 0 skipped**; Testnet **12/12 PASSED** (`mainnet_used=false`); Transformer/LSTM/Ensemble ativos (sintéticos); relatórios `docs/ENGINEERING_B5_*.md` |
| **B6** | Treino neural real e validação de modelos | `PARTIALLY_COMPLETED` — engenharia/testes PASSED; 0/6 modelos qualificados | Dataset B1 certificado (94/94 hashes), Transformer/LSTM/Ensemble rejeitados em BTC/ETH, nenhum artefato promovido; suíte **725 passed, 0 skipped**; ver `docs/ENGINEERING_B6_IMPLEMENTATION_REPORT.md` |
| **B7** | Sandbox funcional, frontend, lifecycle | `PASSED` (funcional) | 25/25 smoke, 3/3 dados, 726 passed/8 skipped; modelos reais ainda reprovados |
| **B8** | Gates G1–G12 centralizados e auditáveis | `PASSED` (engenharia) | `execution/trading_gates.py`; 19 testes B8; 761 passed/8 skipped; `docs/ENGINEERING_B8_*.md` |
| **B9** | Pipeline AI, registry, votação e qualificação OOS | `PASSED` (engenharia); 0/6 modelos reais | 16 testes B9; ativação exige métricas OOS; runtime sintético bloqueado; `docs/ENGINEERING_B9_*.md` |
| **B10** | Integração completa, segurança e prontidão VPS | `PASSED` (engenharia); produção `BLOCKED` | 216 passed na matriz; 46 segurança/startup; preflight 12/12 local; `docs/ENGINEERING_B10_*.md` |
| **B11** | Autonomous Engine Qualification, Testnet real, IA comportamental e segurança | `PASSED` (engenharia/Testnet); produção `BLOCKED` | Testnet **PASSED** (`mainnet_used=false`); 11 cenários IA fail-closed; 7 testes B11; 776 passed/0 skipped/0 failed; `docs/ENGINEERING_B11_*.md` |
| **B12** | AI Core Training, Data Collection and Model Calibration | `COMPLETED_RESEARCH_ONLY`; produção `BLOCKED` | Isotonic em BTC/ETH reais; Brier/ECE melhoram, Sharpe permanece negativo; 9 testes B12; regressão 785 passed/0 skipped; G5/G4 fail-closed; `docs/ENGINEERING_B12_*.md` |

## Entregas verificadas nesta sessão (2026-11-29)

1. **Ambiente reprodutível**: `.venv` + `uv pip sync --torch-backend cpu`
   (idêntico ao CI), `uv pip check` sem conflitos.
2. **PostgreSQL local operante** (16.15) — desbloqueia 4 integrações antes
   `SKIPPED`. Suíte: **435 passed, 0 skipped** antes do novo unit; **440 passed**
   depois.
3. **Harness de sandbox versionado**: `scripts/sandbox/setup_environment.sh`,
   `run_tests.sh`, `checkpoint.py`.
4. **Integridade de concorrência do registry**: 5 testes novos em
   `tests/test_model_registry_concurrency.py` (ativação concorrente, registro
   idempotente, conflito de hash, e corrida perdida determinística).
5. **Correção de defeito real**: `register()` vazava `IntegrityError` bruto na
   corrida perdida; agora devolve a linha vencedora (hashes iguais) ou
   `ValueError` determinístico (hashes diferentes), sem duplicar métricas.
6. **P0-1 resolvido — WebSocket sem token em query**: `authenticate_websocket`
   aceita `Authorization: Bearer`, recusa `?token=` por default (401 + close
   1008) e só permite com `WS_ALLOW_QUERY_TOKEN=true` explícito. 4 testes novos;
   suíte **444 passed**.
7. **P0-3 executado e bloqueado (B8) — isolamento cross-tenant**: prova negativa
   em `tests/test_tenant_isolation_api.py`. Escrita sem autenticação é 401 e o
   payload de `/order` não troca a conta efetiva (invariantes que passam). A
   propriedade de isolamento **não** existe: `api/` não consome
   `core/client_scope.py` e todo o caminho usa `default_account` fixo; o teste
  correspondente é `xfail(strict=True)`. Bloqueio B8 registrado em
  `ENGINEERING_BLOCKERS.md` com pré-requisito de arquitetura.
8. **B8 decidido — single-tenant explícito**: `TENANT_MODE` aceita apenas
   `single`, recusado em Settings e no startup (`multi`/`shared`). Contrato de
   conta compartilhada documentado e testado; `xfail` removido (suíte sem falha
   esperada). Decisão registrada em `docs/ENGINEERING_DECISION_B8_TENANCY.md`
   com as duas opções, custos e caminho de reversão.
9. **B7 — simetria de lock no `mark_rollback`**: advisory lock adquirido na
   mesma ordem de `activate` (linha → advisory) + teste de concorrência
   `activate` vs `mark_rollback`. **Não há defeito reproduzível**: o teste passa
   com e sem a mudança porque os row locks já serializam; registrado como defesa
   em profundidade, não como correção.
10. **B3 iniciado — interface de cofre fail-closed**: `security/credential_vault.py`
    com `CredentialRef`, `VaultUnavailable`, `UnavailableVault`, `InMemoryVault`
    (opt-in, proibido em produção) e `build_vault`; 10 testes provam recusa por
    default e ausência de vazamento em `repr`/`status`/exceção. Backend KMS real
    segue bloqueado.

## B6 — treino real e validação (2026-12-10)

| Item | Resultado |
| --- | --- |
| Dataset | B1 reidratado: 94 ZIPs, 94 hashes de dados, 2 hashes canônicos, 68.638 barras, cobertura 0,999971 |
| Proveniência | `learning/dataset_provenance.py`; provider Binance, UTC, OHLCV/ordem/gaps/cobertura/hash validados |
| Treino | Transformer, LSTM e Ensemble em BTCUSDT/ETHUSDT, 8 épocas, seed 42, split 60/20/20 com purge/embargo |
| Gates | 0/6 modelos qualificados; acurácia OOS < 0,52 e retorno líquido negativo em todos |
| Promoção | Nenhum artefato promovido; runtime continua com os três sintéticos da B5 |
| Testes | **725 passed, 0 failed, 0 skipped**; 17 focados B6 |
| Relatórios | `ENGINEERING_B6_IMPLEMENTATION_REPORT.md`, `_MODEL_VALIDATION_REPORT.md`, `_TEST_EVIDENCE.md`, `_DATA_QUALITY_REPORT.md`, `_BLOCKERS.md` |
| Status | `PARTIALLY_COMPLETED`: engenharia concluída; edge/qualificação de modelo pendente no VPS (B7) |

## Próximas unidades (ordem recomendada)

1. **P0 — Vault de credenciais com KMS** (hoje inexistente em `security/`).
2. **P0 — B3**: escolher provedor KMS e implementar backend real (envelope
   encryption, rotação, auditoria de acesso) antes de integrar `execution/`.
3. **P1 — Writer financeiro autoritativo** e reconciliação multi-ativo.
4. **P2 — Observer contínuo e ponte multi-ativo.**
5. **Fase 3** só com dataset autorizado + proveniência + timezone/gaps.
6. **B8-multi** apenas com provisionamento/backfill/contrato de risco aprovados.


## Fases de engenharia B1–B4 (2026-12-04)

| Fase | Escopo | Status | Evidência |
| --- | --- | --- | --- |
| B1 | Dataset OHLCV | `TESTED` / treino `BLOCKED` (dados) | Manifesto SHA-256; `train_oos` executado, candidato rejeitado pelo gate |
| B2 | Homologação Spot Testnet | `VERIFIED` (testnet); Demo `BLOCKED` por região | `docs/ENGINEERING_B2_HOMOLOGATION_RUN.md` |
| B3 | Cofre KMS e conexão de exchange | `VERIFIED` (HEAD `649a763`) | `docs/ENGINEERING_B3_KMS_CLOSURE.md` |
| **B4** | Identidade multi-usuário, sessões e credenciais por usuário | `IMPLEMENTED` + `TESTED`; aguardando revisão | Suíte `677 passed, 0 skipped`; 141 testes B4; KMS AWS, Binance Testnet e Redis 7 reais; RLS PostgreSQL real |

### B4 — entregas verificadas

1. Identidade persistida em 12 tabelas novas (migração `b4f7c2e9a1d8`, aditiva),
   com Argon2id, lockout persistente, MFA TOTP, reset/troca de senha e auditoria.
2. Sessões server-side com access JWT curto, refresh opaco rotativo (só SHA-256
   persistido), detecção de reuso e CSRF double-submit.
3. Credenciais de exchange por usuário no cofre, contexto KMS completo, versão
   otimista, revogação com remoção de ciphertext e validação assinada com pinning.
4. Isolamento por proprietário no backend e RLS `FORCE` no PostgreSQL, validado
   com role não-superuser.
5. Gate de live por usuário (solicitação, aprovação por admin, revogação,
   emergência global/por usuário) e fábrica de conector testnet/demo; live
   `BLOCKED`.
6. Fundação de WebSocket público com heartbeat, backoff e reconexão.
7. Integrações reais em 2026-12-06: AWS KMS (CMK `us-east-2`) e Binance Spot
   Testnet, 7 testes PASSED, defeito do `SqlExchangeCiphertextStore` corrigido e
   coberto por regressão.
8. B4-LIVE (2026-12-08): `BinanceMainnetAdapter` aceita credencial do cofre;
   `live_execution_arm_v1` (migração `b4d2e4f6a8c0`) e `security/live_arm_store.py`
   (TTL ≤24 h, revogação, expiração); fábrica live exige gate + armadura +
   `LIVE_RISK_CONFIG_APPROVED` + `risk_guard`; rotas `/admin/live/arm`. 11 PASSED,
   live desligado, nenhuma ordem real.
9. B4-WS (2026-12-08): user-data via WebSocket API
   `userDataStream.subscribe.signature` (REST listenKey removido, HTTP 410),
   dedupe, reassinatura em `eventStreamTerminated`/`listenKeyExpired`; 6 PASSED
   com assinatura real na Testnet.
10. B4-RL (2026-12-08): rate limit distribuído com Redis (Lua atômico), chave
    SHA-256, fallback local `degraded`, `X-Forwarded-For` só com proxy confiável;
    7 PASSED (6 com Redis real).
11. Redis de teste: `scripts/sandbox/redis_test_env.sh` + `~/.zia/redis.env`;
    11 testes de `RedisCache` PASSED (antes SKIPPED); `ZIA_REDIS_DISABLE=1`
    mantém 11 SKIPPED.
12. Relatórios: `docs/ENGINEERING_B4_IMPLEMENTATION_REPORT.md`,
   `docs/ENGINEERING_B4_SECURITY_AUDIT.md`,
   `docs/ENGINEERING_B4_TEST_EVIDENCE.md`,
   `docs/ENGINEERING_B4_DATABASE_MIGRATION_REPORT.md`,
   `docs/ENGINEERING_NEXT_PHASE_ROADMAP.md`,
   `docs/ENGINEERING_REDIS_TEST_FIX.md`, `docs/ENGINEERING_REDIS_TEST_EVIDENCE.md`,
   `docs/ENGINEERING_B4_REAL_INTEGRATIONS.md`.

### Pendências B4 (não contam como aprovadas)

Nenhuma pendência de código B4. `B4-KMS` e `B4-EXCH` resolvidos em 2026-12-06;
`B4-LIVE`, `B4-WS` e `B4-RL` resolvidos em 2026-12-08. Live permanece desligado
por política e o Docker do Sandbox segue ausente (B5 `BLOCKED`). Ver
`ENGINEERING_BLOCKERS.md`.

**B5 não iniciada** — depende de revisão humana dos relatórios B4.

## B5 — CONCLUÍDA PARA ESCOPO DE ENGENHARIA/TESTNET (2026-12-10)

- B5.1 inventário/matriz: `docs/ENGINEERING_B5_ENGINE_INVENTORY.md`.
- B5.2/B5.3/B5.4: HOLD auditável de feed + 11 cenários de mercado;
  Transformer/LSTM/Ensemble ativos com inferência determinística; o motor
  exige cobertura integral e retorna HOLD se qualquer artefato faltar.
- B5.5: Binance Spot Testnet real — 12/12 PASSED, compra `2386971` FILLED,
  venda `2387014`, limit `2387020` cancelada, reconciliação `ok`,
  `mainnet_used=false`.
- B5.6: ledger `position_ledger_v1`/`position_fill_v1`, migração
  `b5a1c3e5f7d9`, P&L com taxas, saída parcial, idempotência, restart.
- B5.7: `get_verified_risk_periods` a partir de equity ledger + fills;
  limites diário/semanal/mensal fail-closed; Kelly exige 30 trades/100 fills.
- B5.8: `scripts/analytics/b5_performance_report.py`; amostra n=1,
  P&L +0,0266668 USDT, igual ao buy-and-hold; sem alegação de lucratividade.
- B5.9: kill switch global/por conta, falha de Redis não mascara fill, matriz
  de resiliência completa em `docs/ENGINEERING_B5_TEST_EVIDENCE.md`.
- Suíte completa: **714 passed, 0 failed, 0 skipped**.
- Ausência neural corrigida: Transformer/LSTM/Ensemble treinados, registrados
  `active` e carregados; artefatos sintéticos (`production_eligible=false`).
- Sem commit, push ou deploy; B6 iniciada na trilha de treino neural.

## B6 — INÍCIO (2026-12-10)

- `learning/neural_training.py`: treino determinístico CPU, split cronológico,
  scaler sem lookahead, gates de MSE/acurácia/retorno líquido e registry.
- `learning/ensemble_training.py`: treino Ensemble (RF+XGBoost), mesmos
  features/labels/split e gate de acurácia/retorno líquido.
- `scripts/homologation/b6_neural_training.py`: duas execuções com mesma seed
  produziram métricas idênticas.
- `docs/ENGINEERING_B6_NEURAL_TRAINING_START.md`: escopo, evidências e limites.
- Bloqueio mantido: dataset de mercado autorizado (B1); sem ele, artefatos são
  apenas validação de runtime.

## B7 — SANDBOX FUNCIONAL (2026-12-11)

| Item | Resultado |
| --- | --- |
| Ambiente | 6 vCPU aarch64, 23,84 GiB reportados, 33,51 GiB livres, Python 3.12.3, PostgreSQL 16, Redis 7, sem GPU |
| Frontend | `web/` estático servido por `/ui`; login, dashboard, mercado, análise, ordem manual, logs; token só em memória |
| Backend | `/ui`, `/healthz`, `/token`, `/status`, `/market`, `/core/analyze`, `/logs`, `/order`, `/order/confirm`, `/market-data/collect` |
| Dados | BTCUSDT/ETHUSDT B1, 34.319 barras cada, 1 gap, cobertura 0,999971, hashes canônicos iguais ao manifesto |
| Ingestão | Provider `binance_public`, 19 candles BTC/USDT 1h persistidos |
| Lifecycle | HOLD auditável, votação fail-closed, risco, BUY pendente/deduplicado/confirmado, posição, restart, SELL manual, ledger |
| Modelos | Experimento limitado BTCUSDT 2 épocas: Transformer 0,4845, LSTM 0,4907, Ensemble 0,4366; todos rejeitados |
| Evidência funcional | **25 PASSED, 0 FAILED, 0 SKIPPED; PASSED** (`docs/evidence/b7_functional_validation.json`) |
| Evidência de dados | **3 PASSED, 0 FAILED, 0 SKIPPED; PASSED** (`docs/evidence/b7_data_integrity.json`) |
| Regressão | **726 passed, 8 skipped, 0 failed** em 123,28 s com PostgreSQL real |
| Focada | **19 passed** |
| Segurança | live=false, kill=true, shadow=true, neural=false, Mainnet desabilitada; nenhum segredo em claro |
| Entrega | 7 relatórios B7 + auditoria inicial + 3 evidências JSON; sem commit/push/deploy |
| Status | **PASSED funcional no Sandbox**; modelos reais continuam `PARTIALLY_COMPLETED` (0/6 B6, 0/3 B7) |

### B7 — leitura do resultado

A B7 provou que o Sandbox executa a pilha funcional com código real e limites
controlados. Não provou edge econômico, produção, Mainnet, KMS/Testnet nesta
execução, browser E2E ou soak. O próximo passo é preparar o VPS para walk-forward
multi-fold e treino prolongado, preservando os gates atuais.

## B8–B10 — CONSOLIDAÇÃO FINAL (2026-12-12)

| Item | Resultado |
| --- | --- |
| B8 | `execution/trading_gates.py` com G1–G12 fail-closed; `OrderManager` integra entrada, saída, confirmação e pré-envio; Sniper sem bypass; 19 testes B8 |
| B9 | `model_registry.activate` exige qualificação OOS; 16 testes B9; 0/6 modelos reais promovidos; runtime sintético |
| B10 | Auditoria final, segurança, prontidão VPS, evidência e lacunas; 6 relatórios |
| Regressão | **761 passed, 8 skipped, 0 failed** em 126,76 s com PostgreSQL real |
| Matriz B10 | **216 passed, 0 failed, 0 skipped** em 24,32 s |
| Segurança/startup | **46 passed**; secret scan com 13 fixtures e nenhum segredo real |
| Migração | Alembic head/current `b5a1c3e5f7d9` |
| Preflight | `vps_preflight.py --strict` 12/12 no Sandbox; compose `config -q` válido |
| Skips | 8 condicionais (2 AWS KMS, 5 B4 AWS/Binance, 1 B4 user-data-stream) |
| Flags | live=false, kill=true, shadow=true, neural=false, auto_start=false, tenant single |
| Produção | **BLOCKED**: 0/6 modelos reais, VPS não provisionada, sem soak/latência/throughput/backup-restore na VPS |
| Entrega | Sem commit, push, deploy, Mainnet ou ordem real |

### Leitura do resultado

A B8 provou que o boundary de execução aplica os mesmos gates em todos os
caminhos. A B9 provou que o registry recusa candidatos sem métricas OOS e que
o runtime não promove artefato sintético. A B10 provou que a API, o worker, o
frontend, o banco, o ledger e a reconciliação estão conectados e falham
fechados. Nenhuma dessas provas constitui edge econômico ou autorização live.
O próximo passo é VPS shadow/paper com preflight, TLS, backup/restore,
benchmark, soak, walk-forward e browser E2E; live permanece desligado.

## B11 — AUTONOMOUS ENGINE QUALIFICATION (2026-12-14)

| Item | Resultado |
| --- | --- |
| Testnet real | **PASSED** em 23,939 s; `mainnet_used=false`; compra `4262955`, venda `4263040`, limite `4263067`, proteções `4262962/4262963` canceladas |
| Reconciliação final | `status=ok`, `open_orders_count=0`, sem untracked/unresolved |
| Correções | G2 timestamp em produção/staging; normalização tick/step de stop/alvo; propagação `protection`; cancelamento pós-saída; reconciliação de proteções; mapa de símbolo em `openOrders` |
| IA comportamental | 11 cenários; 0 autorizados; 11 fail-closed; modelos sintéticos `production_eligible=false` |
| Testes B11 | **7 passed** |
| Integrações reais B4/KMS/Testnet/Redis | **31 passed** |
| Regressão completa | **776 passed, 0 failed, 0 skipped** com PostgreSQL/Redis/credenciais |
| Segurança | sem chave/segredo real no repositório; credenciais 600; sem Mainnet/live |
| Produção | **BLOCKED**: 0/6 modelos reais, VPS, soak/latência/throughput, backup/restore e autorização live |
| B12 | **CONDITIONAL**: pode iniciar em VPS shadow/paper; live/Mainnet não autorizados |
| Entrega | 4 relatórios B11 + 2 evidências JSON; sem commit, push ou deploy |

### Leitura do resultado

A B11 qualificou o caminho manual completo com exchange real e corrigiu falhas
de integração que só aparecem em Testnet. A autonomia permanece bloqueada por
G4 porque não há modelo real aprovado; os cenários sintéticos provam o
comportamento fail-closed, não um edge. A próxima unidade é VPS shadow/paper,
com soak, latência, throughput, backup/restore e browser E2E.

## B12 — CALIBRAÇÃO E TESTES EM DADOS REAIS (2026-12-14)

| Item | Resultado |
| --- | --- |
| Dados | BTCUSDT/ETHUSDT B1, 34.319 barras cada, 1 gap, cobertura 0,999971, UTC |
| Split | 60/20/20 com purge/embargo de 3 barras; teste nunca usado no ajuste |
| Modelo | Ensemble RF(200)+XGBoost(200), seed 42, candidato de pesquisa |
| Calibração | Temperature (`T=1,026` BTC; `T=1,070` ETH) e isotonic; isotonic selecionada na validação |
| BTC teste | Brier 0,625372 → 0,620520; ECE 0,034751 → 0,015796; F1 0,362486 → 0,337753 |
| ETH teste | Brier 0,579592 → 0,574929; ECE 0,028769 → 0,012001; F1 0,334298 → 0,333667 |
| Econômico | Sharpe continua negativo: BTC -11,022 → -9,006; ETH -7,602 → -6,915 |
| Threshold | Sharpe positivo só com 1–2 sinais no teste; sem poder estatístico |
| Integração | G5 aceita sinal de maior confiança; G4 bloqueia por `production_eligible=false`; baixa confiança, cobertura incompleta e desacordo viram HOLD |
| Testes B12 | **9 passed**; regressão focada **57 passed**; regressão completa **785 passed/0 skipped** |
| Artefatos | `models/b12_candidates/20261214T200534198483Z/`; RF ~195 MB/símbolo |
| Evidências | `docs/evidence/b12_data_audit.json`, `b12_calibration_study.json`, `b12_confidence_threshold_study.json`, `b12_calibrated_integration.json` |
| Relatórios | `docs/ENGINEERING_B12_PHASE_PLAN.md`, `_IMPLEMENTATION_REPORT.md`, `_VPS_TRANSITION.md` |
| Produção | **BLOCKED**: 0 modelos reais promovidos; VPS/soak/load/backup e autorização live pendentes |
| Entrega | Sem commit, push, deploy, Mainnet ou ordem real |

### Leitura do resultado

A B12 transformou calibração de um relatório isolado em um mecanismo
reutilizável, com ajuste exclusivo na validação, serialização versionada e
wrapper fail-closed. Em dados reais, a isotonic melhorou Brier/ECE e o BSS
contra climatologia, mas não gerou retorno líquido positivo; o F1 caiu
ligeiramente. A integração provou que a calibração não contorna G4: G5 pode
aceitar um sinal calibrado, mas a execução continua bloqueada até aprovação
independente. A próxima unidade é VPS shadow/paper e retreino neural real com
alvo de classificação de 3 classes.

## B13 — baseline de execução preservado (2026-12-17)

Broker virtual, ledger, IDs, fills parciais, cancelamento, OCO e proteções mantidos. Evidência `docs/evidence/b13_execution_focused.log`: **13 passed**. Não houve reescrita sem defeito concreto.

## B14 — engenharia Sandbox e integração autoritativa (2026-12-18)

| Item | Resultado |
| --- | --- |
| Preflight | Transformer/LSTM/Ensemble sintéticos `PENDING_VPS_TRAINING`; candidatos BTC/ETH `READY_FOR_SANDBOX_INFERENCE`, research-only |
| Replay real | Yahoo 120 fechados/120 features válidas `PARTIAL`; Binance 120 fechados/87 features após warmup `PASSED`; futuro bloqueado |
| Execução virtual | Entrada 0,1 BTC a 100; saída a 105; realizado líquido 0,4795; caixa 10000,4795 reconciliado |
| Gates | Matriz controlada **12/12**, backend autoritativo; G8 também aciona G7 para saldo zero |
| API/WS/frontend | Snapshot compartilhado, primeiro-frame auth, token em memória, reconexão limitada; sem browser E2E |
| Testes focados | B14 **19 passed**; focados B13/B7/B8/B6/B9/B14 **95 passed** |
| Regressão local final | **813 passed, 0 failed, 0 skipped, 4 deselected**; PostgreSQL/Redis locais |
| Testnet externo | **4 testes bloqueados**: HTTP451 restricted_location e InvalidStatus; sem credencial declarada aprovada nesta sessão |
| Produção | `BLOCKED`; **0 modelos reais promovidos**; sem VPS/soak/TLS/backup/browser |
| Entrega | Working tree B4–B14, sem commit/push/deploy/Mainnet/ordem real |
| Relatório | `docs/ENGINEERING_B14_IMPLEMENTATION_REPORT.md`, 14 seções; `docs/evidence/b14/*` |

### Leitura do resultado

A B14 validou preflight independente, replay causal sobre dados reais e execução virtual separada. O frontend consulta o snapshot backend sem substituir autorização. As correções concretas envolveram IDs, saída, caixa, WS e contratos legados. A descoberta externa foi preservada como blocker, não como sucesso de autenticação. A próxima unidade é B15 VPS shadow/paper, retreino neural de três classes, validação OOS e reexecução Testnet em região autorizada, sem ativar live.

## B15 — SANDBOX CREDENTIALS AND EXTERNAL DATA PREFLIGHT (2026-12-21)

| Item | Resultado |
| --- | --- |
| Referências autorizadas | **7/7 disponíveis**; Binance/AWS/KMS preservados; Alpha/CoinGecko adicionados somente ao cofre local protegido `0600` |
| Preflight externo/local | **10 passed, 0 failed**: Testnet GET200 inicial, REST/WS públicos, candles, Alpha, CoinGecko, RSS, PostgreSQL, Redis, KMS |
| Testnet sustentada | **BLOCKED_EXTERNAL_REGION_INTERMITTENT**: dois GETs da regressão posterior retornaram451, sem proxy/bypass |
| Dados | Sintéticos, históricos reais, público ao vivo, virtual, Testnet e produção classificados separadamente; nenhuma ordem financeira |
| Velas | `core/candle_analysis.py`; UTC, fechamento/frescor, features causais, anatomia/padrões não direcionais; inválidos/contraditórios HOLD |
| API | `GET /market/candles/analysis`, autenticada, somente leitura de histórico persistido, 35–500 barras, erros sanitizados |
| Testes | B15 **17 passed**; consolidado **104 passed**; local **832 passed/0 failed/0 skipped/2 deselected**; opt-in com **830 passed/4 failed** (2 locais resolvidas, 2 externas) |
| Diagramas | `docs/B15_DATA_AND_LOGIC.mmd`, `docs/B15_CREDENTIAL_STATES.mmd`; PNGs em `docs/evidence/b15/` |
| Relatórios | `docs/ENGINEERING_B15_SANDBOX_PREFLIGHT_REPORT.md`, `docs/ENGINEERING_B15_PHASE_PLAN.md`, `docs/evidence/b15/final_status.json` |
| Produção | **BLOCKED**; 0 modelos reais promovidos; sem commit/push/deploy/Mainnet |
| Próxima unidade | Testnet controlada com estabilidade revisada e limites, depois VPS shadow/paper + qualificação OOS |

A B15 passou no preflight de engenharia, mas a alternância Testnet impede declarar estabilidade sustentada ou qualificação operacional. A análise de velas é causal e explicável, não backtest/edge. Broker, ledger, risco e Gates B14 foram preservados.

## B19 — VALIDAÇÃO DO COMPOSE COMPLETO E FECHAMENTO PRÉ-VPS (2026-12-22)

| Item | Resultado |
| --- | --- |
| Stack | db, db-init, redis, api, worker, frontend e nginx **healthy** (host-net; bridge bloqueada por `iptables raw` no kernel do Sandbox) |
| Defeitos reais corrigidos | 8: capacidades do redis (e DAC_OVERRIDE para reler o AOF), nginx read-only/tmpfs/chown, TLS root:root 0600, tmpfs em lista, allowlist do proxy sem `auth/users`, `API_HOST` configurável |
| Probes TLS | 301 HTTP→HTTPS, HSTS/CSP/X-Frame/nosniff, `/metrics`/`/docs`/`/openapi.json` 404, rotas protegidas 401, WS sem auth fechado |
| Restart/persistência | 55 tabelas e `alembic_version=b16f4a9c8e21` preservados; chave Redis (AOF) sobrevive |
| Falha fechada | Sem Redis: `/readyz` 503; worker não sobe; recuperação 200 |
| Rollback por digest | B18 → B19 → B18, `/livez` e `/readyz` 200 nos três |
| Testnet | `canTrade=true`, `canWithdraw=true` (Spot Testnet; saldo fictício); saque desativado em Mainnet **BLOCKED** |
| Dependências dev | pip-audit 0 vulnerabilidades; Playwright 1.66.1 (atual) |
| Testes | **925 passed, 0 failed, 8 skipped, 1 deselected** |
| Produção | **BLOCKED**; sem commit/push/deploy |
| Relatório | `docs/ENGINEERING_B19_REPORT.md` |

## B19.1 — FECHAMENTO FINAL DO BACKEND E CONSOLIDAÇÃO DO RELEASE (2026-12-23)

| Item | Resultado |
| --- | --- |
| Continuidade | HEAD = origin/master `649a763…`; 68 modificados + 207 não rastreados; proposta de commit 377 arquivos (7,4 MB); nada descartado |
| Integração runtime | Probe: 15/15 componentes, 18/18 atributos do engine; `neural_models_ready=false`; modelos sintéticos não promovidos |
| Defeitos corrigidos | WS do dashboard (accept antes do 1º frame, 1008 em falha); restart policy no Compose sandbox (6 serviços); log em whale_detector |
| Frontend/backend | Contrato estático + API via proxy + browser E2E (0 JS errors, 0 5xx); ordem manual rejeitada; logout OK |
| Segurança | gitleaks dir 25 (FP) / histórico 15 (legado 2025, nenhum B4–B19); KMS e Mainnet = bloqueadores externos |
| Testes | **930 passed, 0 failed, 8 skipped (externos), 1 deselected (rodado à parte: passed)** |
| RC | `v17.0.0-b19.1-rc1` proposto; backend `sha256:6c47a75c…`; frontend `sha256:a2b1e875…` |
| Classificação | **READY FOR CONTROLLED VPS STAGING** (produção não pronta; live desligado) |
| Relatórios | `docs/B19_1_FINAL_BACKEND_CLOSURE_REPORT.md`, `_CORE_INTEGRATION_MATRIX`, `_FRONTEND_BACKEND_VALIDATION`, `_GITHUB_SYNC_REPORT`, `_RELEASE_CANDIDATE_MANIFEST`, `_VPS_READINESS_CHECKLIST` |
| Pendente | Autorização para commit/push/tag e staging VPS; B20 não iniciada |

## B19.2 — CONSOLIDAÇÃO DO REPOSITÓRIO GITHUB (2026-12-27)

| Item | Resultado |
| --- | --- |
| Branch | `upgrade/b19-repository-consolidation` a partir de `c47173b` (tag `v17.0.0-b19.1-rc1`) |
| CI do master | Falhou em `038a117`/`c47173b`: job `secrets` (nome do asset do gitleaks + histórico legado) e job `test` (datasets fora do Git e `models/b12_candidates` de 374 MB) |
| Correções | gitleaks escopado a commits novos com checksum obrigatório; datasets certificados versionados; marker `local_model_artifacts`; job `frontend` (npm ci/build/contrato); smoke `/app/` na imagem |
| PR #49 | Integrado com correções: login `username` via `/token` + `/users/me`, `/exchange-credentials`, `/system/status` + WS `b14_ws_auth_v1`, deps atualizadas (React 19.3.1/Vite 8.4.6/axios 1.23.0), Dockerfile multi-stage, nginx `/app/` |
| PRs #35–#38 | Não integrados: drafts de novembro, 13 commits atrás, cofre duplicado (#36), migrations irmãs sobre `c3f1e2a9b7d4`; decisão do usuário pendente |
| Testes | Suíte completa 938 passed / 0 failed / 8 skipped / 1 deselected; simulação CI limpa 917 passed / 0 failed / 30 skipped; contrato React 8 passed; browser E2E PASSED |
| Relatórios | `docs/B19_REPOSITORY_CONSOLIDATION_REPORT.md`, `B19_FINAL_ARCHITECTURE.md`, `B19_PR_INTEGRATION_MATRIX.md`, `B19_SANDBOX_VALIDATION_REPORT.md`, `B19_GITHUB_RELEASE_STATUS.md` |
| Pendente | Revisão humana do PR; decisão #35–#38; CI verde no PR; staging VPS |

## B19.3 — RECOVERY E CONSOLIDAÇÃO DO REPOSITÓRIO (2026-12-28)

| Item | Resultado |
| --- | --- |
| Merges | #50 `4562230`, #51 `0d91aa6` (passkeys), #52 `c211832` (vault), #53 `270c42b` (gateway), #54 `4a77e80` (ledger), #55 `fd9bb4a` (README/CI/nginx) — CI verde |
| Alembic | cabeça única `d8a11c4e52f0`; passo de CI single-head + `alembic check` |
| Testes | 974 passed / 0 failed (com PG+modelos); 953 passed (worktree limpa) |
| Gates | passkey MFA/enrollment, lease vault e gateway read-only desligados por padrão |
| Pendente | VPS (KMS, RLS, Testnet, soak), produtor do ledger autoritativo, rotação de credenciais |
| Relatório | `docs/B19_3_REPOSITORY_RECOVERY_REPORT.md` |

## B19.5 — FINAL SANDBOX CONSOLIDATION & VPS READINESS (2026-12-31)

| Item | Resultado |
| --- | --- |
| Merge PR #56 (B19.4) | MERGED 2026-12-30T01:26:37Z, `ffcf6209`; CI pull_request e push master `success` |
| PRs obsoletos | #37 e #49 fechados (integrados via #53/#50); 0 PRs abertos |
| Branches remotas | 38 antigas apagadas (SHAs em `docs/evidence/b195/deleted_branches.txt`); restam `master`, `main`, `development` |
| D — Gateway público | `infra/binance_public_gateway.py`: klines/ticker/volume/book/trades/filtros/volatilidade, sync de relógio, peso 1M, 418/429, backoff, proveniência `real_market`; WS builder + normalizador — IMPLEMENTED / LOGICALLY VALIDATED |
| E — Provedores gratuitos | `infra/external_providers.py`: CoinGecko, GDELT, FRED, brapi, Alpha Vantage, NewsAPI, arquivos Binance; isolamento de falhas e credenciais ausentes sem crash — IMPLEMENTED / LOGICALLY VALIDATED |
| F — Execução Testnet | `execution/binance_testnet_execution_adapter.py` + `execution/symbol_rules.py`: autorização explícita, caps, idempotência, reconciliação sem reenvio, emergency stop, fatos de ledger — IMPLEMENTED / LOGICALLY VALIDATED; execução real **BLOCKED** (sem credenciais) |
| J — Isolamento de ledger | backtest não existe como conta de ledger; mistura de classes bloqueada — LOGICALLY VALIDATED |
| K — Frontend | `/market?symbol=` corrigido; badges SIMULATED/BACKTEST/TESTNET/LIVE e LIVE OFF — IMPLEMENTED |
| L — Infra | limites CPU/memória em api/worker/frontend/nginx; `scripts/deploy_rollback.sh` (dry-run, sem `down -v`) |
| Testes | **1012 passed, 0 failed, 11 skipped** (PG16 + Redis 7; worktree limpa no commit `ddf75f4`); focados B19.5 **28 passed** |
| Alembic | cabeça única `d8a11c4e52f0`; `alembic check` limpo; nenhuma migration nova |
| Pendente | Revisão humana + CI verde no PR B19.5; merge explícito; VPS (KMS, TLS, credenciais Testnet, soak ≥ 72 h, treino/OOS) |
| Relatórios | `docs/ENGINEERING_B19_5_FINAL_SANDBOX_READINESS_REPORT.md`, `docs/ENGINEERING_B19_5_TEST_EVIDENCE.md` |
