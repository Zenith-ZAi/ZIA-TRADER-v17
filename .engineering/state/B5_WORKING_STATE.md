# B5 working state (2026-12-08/09)

Repo: `/home/ubuntu/work/ZIA-TRADER-v17` (master @ 649a763, sem commit/push/deploy).
Prompt B5: `/home/ubuntu/upload/FaseB5.txt` (frontend fora de escopo; lógica de negociação).
Docker: instalado via apt (docker.io 29.1.3), daemon ativo; rede bridge falha por
iptables raw ausente, containers funcionam com `--network host`. Imagem
`zia-trader:b5-audit` construída com sucesso; compose config OK.
Redis: `sudo systemctl start redis-server` (parou após resume); PING/PONG.

## Concluído
- B5.1 inventário: `docs/ENGINEERING_B5_ENGINE_INVENTORY.md` (matriz IMPLEMENTED/
  PARTIAL/MISSING, lacunas priorizadas).
- B5.6 ledger: `execution/position_manager.py` + tabelas `position_ledger_v1` e
  `position_fill_v1` em `database.py` + migração `b5a1c3e5f7d9` (head novo).
  Preço médio ponderado, taxas de entrada/saída, P&L realizado, saída parcial,
  idempotência por `fill_key`, reconciliação ledger×saldos, restart recovery.
  `ExecutionEngine` integra ledger, registra fill parcial e reduz posição;
  `OrderManager.submit_exit` aceita quantidade parcial e `cancel()`.
- B5.2/B5.3: `build_feed_hold_observation` + `RoboTraderUnified._record_feed_hold`
  persistem HOLD auditável (observação + decision snapshot) quando feed falha.
  `reconcile_runtime_positions` restaura do ledger.
- B5.4: `tests/test_b5_market_scenarios.py` cobre A–J (tendências, lateral,
  volatilidade, movimento súbito, falso rompimento, reversão, dados
  insuficientes, baixa liquidez, WS interruption, timeout API).
- B5.5: `scripts/homologation/b5_testnet_evidence.py` → **PASSED 11/11 passos**
  (connectivity/TLS/time offset, filtros LOT_SIZE/PRICE_FILTER/NOTIONAL,
  saldos, quote, market buy real `2385154` FILLED, ledger, market sell real
  `2385164`, P&L, limit order `2385166` open, cancel CANCELED, reconciliation).
  Evidência completa: `/tmp/b5_testnet.json` (copiar para docs/evidências).
- Correções reais: `RiskAI` account_id por executor (antes hardcoded
  default_account); quantidade normalizada pelo adapter no fill/partial;
  `StreamStats.connection_attempts`; ExecutionEngine respeita order_type.
- Testes: `tests/test_b5_position_ledger.py` (6), `test_b5_decision_audit.py`
  (3), `test_b5_market_scenarios.py` (11), `test_execution_persistence.py`
  atualizado (parcial agora persiste quantidade executada).

## Pendente
1. Rodar suíte completa (esperado ~697 passed) e corrigir regressões.
2. B5.7: limites de risco já derivados de equity ledger + fills; validar testes
   de exposição/perda diária/drawdown/kill switch/isolamento por usuário.
3. B5.8: performance report a partir de fills/ledger (win rate, PF, fees,
   expectância, drawdown, benchmarks HOLD/baseline).
4. B5.9: resiliência (Redis/Postgres/WS/API timeout/restart/duplicados/kill
   switch/revogação) e regressão.
5. Relatórios obrigatórios: `ENGINEERING_B5_IMPLEMENTATION_REPORT.md`,
   `ENGINEERING_B5_MARKET_INTELLIGENCE_REPORT.md`,
   `ENGINEERING_B5_TESTNET_EXECUTION_REPORT.md`,
   `ENGINEERING_B5_POSITION_MANAGEMENT_REPORT.md`,
   `ENGINEERING_B5_PERFORMANCE_REPORT.md`,
   `ENGINEERING_B5_TEST_EVIDENCE.md`.
6. Atualizar blockers/tracker/state/roadmap; git status; resposta em PT-BR.
7. Salvar JSON de evidência em `docs/evidence/b5_testnet_evidence.json`
   (redigido, sem chaves).

## Comandos
- Suíte: `cd ~/work/ZIA-TRADER-v17 && source .venv/bin/activate && set -a && . ~/.zia/b4.env && set +a && unset DATABASE_URL && export PATH=/usr/lib/postgresql/16/bin:$PATH && export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test" && PYTHONPATH=.:tests python -m pytest -q`
- Testnet: `source .venv/bin/activate && set -a && . ~/.zia/b4.env && set +a && PYTHONPATH=.:tests python scripts/homologation/b5_testnet_evidence.py`
- Redis: `sudo systemctl start redis-server`.

## Fechamento 2026-12-10

- Suíte final: **714 passed, 0 failed, 0 skipped**.
- Ausência neural corrigida: Transformer/LSTM/Ensemble ativos no registry e
  carregados pelo runtime; cobertura integral exigida (falta força HOLD);
  artefatos sintéticos (`production_eligible=false`).
- Benchmark de estratégias: sinal técnico com retorno líquido negativo nos três
  cenários sintéticos após 10 bps/lado; registrado sem maquiar.
- B5 concluída para engenharia/Testnet; performance econômica inconclusiva.
- Sem commit/push/deploy; B6 iniciada na trilha neural.
