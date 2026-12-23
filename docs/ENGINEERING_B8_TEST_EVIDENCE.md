# ENGINEERING B8 — TEST EVIDENCE

Data: 2026-12-12 (UTC) · Ambiente: Manus Sandbox
`sandbox:root:SA6pCdyQFvRt3QNtDCcgH9` · Branch `master` · HEAD `649a763`
· Sem commit, push, deploy, Mainnet ou ordem financeira real.

## 1. Comandos executados

```bash
# Suíte dedicada B8
.venv/bin/python -m pytest -q tests/test_b8_trading_gates.py

# Foco de segurança e regressão de OrderManager
.venv/bin/python -m pytest -q \
  tests/test_b8_trading_gates.py \
  tests/test_final_safety_gates.py \
  tests/test_upgrade2.py \
  tests/test_dynamic_autonomy_gates.py

# Regressão completa com PostgreSQL
TEST_DATABASE_URL=postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/zia_test \
  .venv/bin/python -m pytest -q -rs
```

## 2. Resultados reais

| Execução | Resultado | Falhas | Skips |
| --- | --- | --- | --- |
| Suíte B8 | **19 passed** | 0 | 0 |
| Foco de segurança | **43 passed** | 0 | 0 |
| Regressão completa | **745 passed** | 0 | **8** |

A suíte B8 tem 19 testes; os outros 24 do foco são os testes de segurança
existentes que foram preservados. A regressão completa foi executada em
PostgreSQL 16 local (`zia_test`) e levou aproximadamente 2 minutos e 3 segundos.

## 3. Cobertura por teste

| Teste | Gate/foco | Resultado |
| --- | --- | --- |
| `test_all_twelve_gates_are_reported_for_a_manual_buy` | G1–G12, BUY manual, auditoria | PASS |
| `test_manual_sell_without_persisted_position_is_blocked_by_g10` | SELL sem posição/short | PASS |
| `test_ai_buy_without_model_vote_is_blocked_by_g4` | modelo ausente | PASS |
| `test_ai_buy_with_hold_vote_is_blocked_by_g5` | HOLD/conflito | PASS |
| `test_ai_buy_with_approved_buy_vote_passes` | BUY AI aprovado | PASS |
| `test_invalid_market_data_is_blocked_by_g2` | preço/qualidade | PASS |
| `test_stale_quote_is_blocked_by_g2` | cotação expirada | PASS |
| `test_risk_rejection_is_blocked_by_g7` | risco | PASS |
| `test_missing_account_state_is_blocked_by_g8` | conta | PASS |
| `test_multi_tenant_mode_is_blocked_by_g8` | tenant | PASS |
| `test_disabled_manual_trading_is_blocked_by_g9` | autorização | PASS |
| `test_kill_switch_is_blocked_by_g11` | kill switch | PASS |
| `test_reconciliation_failure_is_blocked_by_g12` | reconciliação | PASS |
| `test_audit_failure_fails_closed` | auditoria | PASS |
| `test_exit_reduction_does_not_require_a_new_model_vote` | SELL/redução | PASS |
| `test_oversell_exit_is_blocked_by_g10` | oversell | PASS |
| `test_duplicate_manual_entry_reuses_pending_token` | duplicidade | PASS |
| `test_exchange_filters_floor_quantity_without_increasing_it` | stepSize/tickSize | PASS |
| `test_exchange_filter_rejection_is_fail_closed` | minNotional/filtros | PASS |

## 4. Skips condicionais preservados

A regressão completa manteve **8 skips**, todos por ausência de credenciais
externas; nenhum foi convertido em PASSED:

| Arquivo | Quantidade | Dependência |
| --- | --- | --- |
| `tests/test_aws_kms_integration.py` | 2 | `ZIA_AWS_KMS_KEY_ID` + credencial AWS real |
| `tests/test_b4_real_integrations.py` | 5 | AWS KMS real e `BINANCE_TESTNET_KEY/SECRET` |
| `tests/test_b4_user_data_stream.py` | 1 | `BINANCE_TESTNET_KEY/SECRET` |

Nenhuma chamada externa foi feita nesses testes. A B10 deve registrar a
procedência dessas credenciais no VPS sem expor valores.

## 5. Warnings

A suíte emite dois warnings não bloqueantes:

- `PendingDeprecationWarning` do `python-multipart` via Starlette;
- `DeprecationWarning` do TestClient sobre cookies por requisição.

Nenhum warning foi ocultado nem tratado como falha de gate.

## 6. Limitações de execução

- Não houve Mainnet, deploy, stress, soak de 24–72 h ou treino longo.
- O runtime sintético não possui modelo `production_eligible`; G4 bloqueia
  autonomia real por desenho.
- A latência/throughput de um VPS real não foi medida.
- A validação de KMS/Binance Testnet permanece dependente de credenciais
  externas e está documentada como skipped, não como aprovada.

## 7. Evidência estruturada

O arquivo `docs/evidence/b8_gate_tests.json` registra ambiente, comandos,
contagens, cobertura e limitações em formato consumível por automação.
