# ENGINEERING_B5_TEST_EVIDENCE

Data: 2026-12-09 (UTC) · Branch `master` · HEAD `649a763` (sem commit/push/deploy).

## 1. Comando da suíte completa

```bash
cd ~/work/ZIA-TRADER-v17
source .venv/bin/activate
set -a && . ~/.zia/b4.env && set +a
unset DATABASE_URL
export PATH=/usr/lib/postgresql/16/bin:$PATH
export TEST_DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test"
PYTHONPATH=.:tests python -m pytest -q
```

Resultado final: **714 passed, 0 failed, 0 skipped** (126,76 s), 2 warnings de
depreciação (Starlette/httpx), sem relação com B5/B6.

Baseline B4: 677 passed. Delta B5: **+31 testes** (6 ledger + 3 decisão +
11 cenários + 6 resiliência + 5 estratégias). Delta B6 inicial: **+6 testes**
neurais/Ensemble (total 714).

## 2. Testes focados B5

| Arquivo | Testes | Resultado |
| --- | --- | --- |
| `tests/test_b5_position_ledger.py` | 6 | PASSED |
| `tests/test_b5_decision_audit.py` | 3 | PASSED |
| `tests/test_b5_market_scenarios.py` | 11 | PASSED |
| `tests/test_b5_resilience.py` | 6 | PASSED |
| `tests/test_risk_period_kelly_contract.py` | 9 | PASSED |
| `tests/test_execution_persistence.py` | contrato de fill parcial | PASSED |
| `tests/test_upgrade2.py` | ajuste de assinatura `RiskAI(account_id)` | PASSED |
| `tests/test_b5_strategy_algorithms.py` | causalidade/determinismo de sinal, pullback e reversão | PASSED |
| `tests/test_b6_neural_training.py` | treino/promoção Transformer/LSTM/Ensemble, scaler, carga, artefato adulterado e HOLD por cobertura incompleta | PASSED |

## 3. Matriz B5.9 — resiliência

| Item exigido | Evidência | Status |
| --- | --- | --- |
| Interrupção Redis | `test_redis_outage_after_fill_keeps_ledger_truth` | PASSED |
| Interrupção PostgreSQL | `test_kill_switch_database_failure_fails_closed` (fail-closed) + testes de reconciliação/restart | PASSED |
| Interrupção WebSocket | `test_websocket_interruption_reconnects_then_fails_without_fabricating_events` | PASSED |
| Timeout de API de exchange | `test_exchange_api_timeout_does_not_create_position` | PASSED |
| Restart com posição aberta | `test_position_survives_restart_and_can_close`; `test_intent_oco_reconcile_and_restart_are_safe` | PASSED |
| Eventos duplicados | `test_duplicate_fill_is_idempotent`; `test_duplicate_fill_key_is_idempotent_across_restart` | PASSED |
| Requisições de ordem duplicadas | `test_duplicate_call_after_filled_response_does_not_send_again`; `test_partial_fill_is_refreshed_before_duplicate_call` | PASSED |
| Execução parcial | `test_execution_engine_partial_exit_keeps_position_open` | PASSED (teste; não houve fill parcial real) |
| Market data inválido | cenários `insufficient_data`, `low_liquidity`, validação de features | PASSED |
| Artefato de modelo inválido | `test_runtime_ensemble_requires_active_registry_version_and_matching_hash` | PASSED |
| Ativação de kill switch | `test_global_emergency_disable_blocks_order`, `test_account_emergency_disable_is_isolated`, `test_settings_emergency_flag_blocks_without_db` | PASSED |
| Revogação de credencial | `test_expired_and_revoked_authorizations_block` (LiveGate) | PASSED |

## 3.1 Evidências novas (2026-12-10)

- `docs/evidence/b5_neural_activation.json`: Transformer/LSTM/Ensemble
  promovidos, registry ativo e métricas OOS.
- `docs/evidence/b5_neural_runtime_check.json`: runtime carrega os três com
  `ready=true`/`ensemble_ready=true`, scaler e pesos 0,30/0,30/0,40.
- `docs/evidence/b5_strategy_benchmark.json`: benchmark determinístico de
  alta/baixa/lateral; sinal técnico teve retorno líquido negativo após 10 bps
  por lado nos três cenários — resultado registrado sem maquiagem.
- `docs/evidence/b6_neural_training_run1.json` e `run2.json`: mesma seed →
  fingerprint e métricas idênticas.

## 4. Evidência Testnet

`docs/evidence/b5_testnet_evidence.json` — `result=PASSED`, 12/12 passos,
`mainnet_used=false`, ordens `2386971` (buy FILLED), `2387014` (sell),
`2387020` (limit aberta e CANCELED), reconciliação `ok`, posição local zerada.
Nenhum segredo no arquivo (verificação por grep = 0).

## 5. Evidência de performance

`docs/evidence/b5_performance.json` — 2 fills, P&L +0,0266668 USDT, taxas 0,
Kelly `DISABLED_INSUFFICIENT_SAMPLES`, benchmark buy-and-hold igual à
estratégia. Sem alegação de lucratividade.

## 6. Itens não implementados / bloqueados

| Item | Status | Motivo |
| --- | --- | --- |
| Pesos neurais reais 0,30/0,30/0,40 | PASSED (runtime sintético) | Transformer/LSTM/Ensemble ativos e carregados; artefatos sintéticos, sem edge de mercado |
| Acurácia por regime/timeframe | NOT IMPLEMENTED | sem dataset autorizado e amostra insuficiente |
| Soak prolongado de market data em produção | NOT IMPLEMENTED | escopo Testnet e sessão limitada |
| Fill parcial real de exchange | NOT OBSERVED (coberto por teste) | mercado Testnet preencheu integralmente |

Nenhum item acima foi marcado como PASSED. `SKIPPED` = 0.
